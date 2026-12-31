"""Phase 4 agentic layer: a LangGraph supervisor over three tools.

    START -> memory -> route ──┬──> graph ─────────────┐
                               ├──> documents_retrieve ─┼─(fast path, confident)──> documents_finish
                               │        ^               └─> documents_grade ─┬─> documents_finish
                               │        └──── documents_rewrite <────────────┘ (not good, attempts left)
                               ├──> sql
                               └──> synthesize -> save -> END
    after each tool, `next_tool` sends the run to the next planned tool (graph -> documents -> sql)
    or to synthesize.

- The Principal (tenant, role, clearance, topics) comes from the verified token and travels in
  the run's config, never in the state: no node can widen it. Documents use the phase 3
  retrieval (the Qdrant filter on every query), the graph filters every query on the same
  access fields, and SQL is validated, tenant-rewritten and run read-only (sql_tool).
- Every node is a traced stage (`agent.<node>`, with the attempt number for retries), so a
  trace shows the plan, each retrieval attempt with its grades and rewrite, the graph query
  and the SQL.
- Conversation memory is the LangGraph checkpointer (MemorySaver, in process): the thread id is
  `<tenant>:<user>:<conversation id>`, built from the token, so a user can only continue their
  own conversations. Phase 5 can swap in a Postgres or Redis checkpointer.
- Phase 5 (safety and reliability):
    * `run()` checks the question first (guardrails.check_input: PII masked, prompt injection,
      abuse and off-topic blocked and audited); the graph only ever sees the masked question.
    * `cache_lookup` (after memory, so follow-ups are keyed on the standalone question) serves a
      cached answer for the same tenant, role, access scope and question; `cache_store` saves
      answers that needed no fallback.
    * retrieved chunks pass the context guard (indirect prompt injection) before generation, and
      the answer passes the output guard (citations, grounding, PII) in `synthesize`.
    * every LLM call goes through the model router (Groq -> Gemini -> the offline path), and the
      document search, Postgres and Neo4j sit behind circuit breakers. A tool whose dependency is
      down reports it, the other tools still answer, and the turn is marked `degraded` (never cached).

    START -> memory -> cache_lookup ──(hit)──> save -> END
                            └──(miss)──> route -> tools ... -> synthesize -> cache_store -> save
"""
from __future__ import annotations
import time, uuid
from typing import TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from .. import rag
from ..config import settings
from ..generation.base import DONT_KNOW, GenResult
from ..generation.factory import fallback_generator, primary_generator
from ..retrieval import retriever
from ..retrieval.retriever import Hit
from .. import cache, resilience
from ..safety import guardrails
from ..security import audit
from ..security.principal import Principal
from ..tracing import current_request_id, restore, snapshot, stage, start_trace
from ..observability import recorder
from . import crag, kg, memory, router, sql_tool
from .llm import agent_llm


class AgentState(TypedDict, total=False):
    # kept across turns (checkpointer)
    history: list
    # per turn
    question: str
    resolved: str
    memory: dict
    plan: dict
    pending: list
    graph: dict | None
    sql: dict | None
    attempts: list          # CRAG attempts: query, hits (as dicts), grades, verdict, rewrite
    doc_query: str
    doc_question: str       # the part of the question the documents answer (graded against)
    docs: dict | None       # chosen attempt: answer, citations, hits, verdict
    answer: str
    knows: bool
    citations: list
    topic: str | None
    topic_name: str | None
    # phase 5
    cache: dict             # hit or miss, backend, key prefix
    guard: dict             # output guard decision; context guard drops
    degraded: list          # fallbacks used in this turn (never cached)
    models: dict            # which model answered each step


PER_TURN = {"question": "", "resolved": "", "memory": {}, "plan": {}, "pending": [], "graph": None, "sql": None,
            "attempts": [], "doc_query": "", "doc_question": "", "docs": None, "answer": "", "knows": False, "citations": [],
            "topic": None, "topic_name": None, "cache": {}, "guard": {}, "degraded": [], "models": {}}


def _ctx(config) -> tuple[Principal, dict]:
    c = config["configurable"]
    restore(c.get("trace"))
    return c["principal"], c


def _hit_dict(h: Hit) -> dict:
    return {"score": h.score, "payload": h.payload, "scores": h.scores, "status": h.status}


def _hit(d: dict) -> Hit:
    return Hit(d["score"], d["payload"], d.get("scores", {}), d.get("status"))


# ---------------------------------------------------------------- phase 5 hooks

def input_guard(question: str, pr: Principal) -> str:
    """The question was checked and PII-masked in run() before the graph started (guardrails.check_input);
    this masks again so a caller that invokes the graph directly can't skip the masking."""
    from ..safety import pii
    return pii.mask(question)


def output_guard(answer: str, knows: bool, passages: list, facts: list) -> guardrails.OutputDecision:
    """Citations, grounding against the passages and facts, PII masking (guardrails.check_output)."""
    return guardrails.check_output(answer, knows, passages, facts)


def _degraded(state, *reasons) -> list:
    return list(state.get("degraded") or []) + [r for r in reasons if r]


# ---------------------------------------------------------------- nodes

def n_memory(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    q = input_guard(state["question"], pr)
    resolved, info = memory.resolve(q, state.get("history") or [])
    return {"resolved": resolved, "memory": info}


def _cache_key(state, c, pr):
    return cache.answer_key("chat", state["resolved"], pr, version=c.get("version") or settings.version_mode,
                            as_of=c.get("as_of"), top_k=c.get("top_k"), routes=c.get("force_routes") or [])


CACHED_FIELDS = ("answer", "knows", "citations", "plan", "graph", "sql", "docs", "attempts", "topic", "topic_name",
                 "guard", "models")


def n_cache_lookup(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    if c.get("no_cache") or not settings.cache:
        return {"cache": {"hit": False, "used": False, "reason": "cache off for this request" if c.get("no_cache") else "CACHE=false"}}
    key, parts = _cache_key(state, c, pr)
    val = cache.get_answer(key, parts)
    if not val:
        return {"cache": {"hit": False, "used": True, "backend": cache.backend().name, "key": key[-12:]}}
    out = {k: val[k] for k in CACHED_FIELDS if k in val}
    out["cache"] = {"hit": True, "used": True, "backend": cache.backend().name, "key": key[-12:],
                    "age_s": round(time.time() - val.get("_stored_at", time.time()), 1),
                    "original_trace_id": val.get("trace_id")}
    return out


def after_cache(state: AgentState) -> str:
    return "save" if (state.get("cache") or {}).get("hit") else "route"


def n_cache_store(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    info = dict(state.get("cache") or {})
    if not info.get("used"):
        return {}
    guard = state.get("guard") or {}
    skip = None
    if state.get("degraded"):
        skip = "degraded: " + "; ".join(state["degraded"])[:200]
    elif (guard.get("output") or {}).get("action") == "refuse":
        skip = "the output guard refused the answer"
    key, _ = _cache_key(state, c, pr)
    docs = dict(state.get("docs") or {})
    docs.pop("context", None)
    attempts = [{**a, "hits": [{"payload": {"doc_id": h["payload"]["doc_id"]}} for h in a.get("hits", [])[:3]]}
                for a in state.get("attempts") or []]
    value = {**{k: state.get(k) for k in CACHED_FIELDS}, "docs": docs or None, "attempts": attempts,
             "trace_id": (c.get("trace") or {}).get("trace_id")}
    where = cache.put_answer(key, value, skip)
    info.update({"stored": where is not None, "skip_reason": skip})
    return {"cache": info}


def n_route(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    plan = router.route(state["resolved"], pr)
    if c.get("force_routes"):
        plan = router.Plan(router._order(c["force_routes"]), False, "request", ["routes set by the request"])
    doc_q = state["resolved"]
    if "sql" in plan.routes and "documents" in plan.routes:
        doc_q, _ = router.split_question(doc_q)
    return {"plan": plan.public(), "pending": list(plan.routes), "doc_query": doc_q, "doc_question": doc_q}


def next_tool(state: AgentState) -> str:
    p = state.get("pending") or []
    return {"graph": "graph", "documents": "documents_retrieve", "sql": "sql"}[p[0]] if p else "synthesize"


def _pop(state, name):
    return [r for r in (state.get("pending") or []) if r != name]


def n_graph(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    degraded = []
    with stage("agent.graph", input=state["resolved"]) as s:
        g = kg.backend()
        if g.name == "neo4j":
            try:
                res = resilience.call("graph", kg.answer, state["resolved"], pr, graph=g)
            except Exception as e:  # Neo4j down or circuit open: same graph, in memory
                s.status = "fallback"; s.note(reason=f"{type(e).__name__}: {e}"[:200], fallback="memory")
                res = kg.answer(state["resolved"], pr, graph=kg.memory_backend())
                degraded.append("graph: Neo4j unavailable, in-memory graph used")
        else:
            res = kg.answer(state["resolved"], pr, graph=g)
        s.note(intent=res.intent, found=res.found, backend=res.backend)
    return {"graph": res.public(), "pending": _pop(state, "graph"), "degraded": _degraded(state, *degraded)}


def n_documents_retrieve(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    attempts = list(state.get("attempts") or [])
    n = len(attempts) + 1
    q = state.get("doc_query") or state["resolved"]
    with stage("agent.documents.retrieve", input=q, attempt=n) as s:
        try:
            r = retriever.retrieve(q, c.get("top_k"), principal=pr, version=c.get("version"), as_of=c.get("as_of"))
        except (resilience.BreakerOpen, resilience.DependencyError) as e:
            s.status = "fallback"; s.note(reason=str(e)[:300], degraded=True)
            att = {"n": n, "query": q, "hits": [], "refused": True, "reason": "unavailable", "unavailable": True,
                   "retrieval": {"mode": None, "reranker": None, "refused": True, "reason": "unavailable",
                                 "known_ids": [], "unknown_ids": [], "version": {}},
                   "refusal_text": "The document search is temporarily unavailable, so I can't answer from the documents right now.",
                   "pinned": False, "grades": [], "verdict": "refused", "grader": "skipped (search unavailable)",
                   "fast_path": False}
            return {"attempts": attempts + [att], "degraded": _degraded(state, "documents: search unavailable")}
        att = {"n": n, "query": q, "hits": [_hit_dict(h) for h in r.hits], "refused": r.refused, "reason": r.reason,
               "retrieval": {"mode": r.mode, "reranker": r.reranker, "refused": r.refused, "reason": r.reason,
                             "known_ids": r.known_ids, "unknown_ids": r.unknown_ids, "version": r.version.public()},
               "refusal_text": rag._refusal(r) if r.refused else None,
               "pinned": bool(r.known_ids), "grades": [], "verdict": None, "grader": None}
        top = max((h.scores.get("rerank", 0.0) for h in r.hits), default=0.0)
        fast = bool(state.get("plan", {}).get("fast")) and n == 1 and not r.refused and (r.known_ids or top >= settings.fast_path_score)
        att["fast_path"] = fast
        if fast:
            att["verdict"], att["grader"] = "correct", "skipped (fast path)"
        s.note(hits=len(r.hits), refused=r.refused, reason=r.reason, top_rerank=top, fast_path=fast)
        s.set_output([(h.doc_id, h.payload.get("paragraph"), h.score) for h in r.hits])
    attempts.append(att)
    return {"attempts": attempts}


def after_retrieve(state: AgentState) -> str:
    a = state["attempts"][-1]
    return "documents_finish" if a.get("fast_path") or a.get("unavailable") else "documents_grade"


def n_documents_grade(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    attempts = list(state["attempts"])
    a = dict(attempts[-1])
    with stage("agent.documents.grade", input=state["resolved"], attempt=a["n"]) as s:
        # grade against the user's question, not the rewritten query
        grades, grader = crag.grade(state.get("doc_question") or state["resolved"], [h["payload"] for h in a["hits"]])
        a["grades"], a["grader"] = grades, grader
        a["verdict"] = crag.verdict(grades, a["reason"])
        s.note(verdict=a["verdict"], grader=grader, best=max(grades, default=0.0),
               grades=[(h["payload"]["doc_id"], g) for h, g in zip(a["hits"], grades)])
        s.set_output(a["verdict"])
    attempts[-1] = a
    return {"attempts": attempts}


def after_grade(state: AgentState) -> str:
    a = state["attempts"][-1]
    if a["verdict"] in ("correct", "refused"):
        return "documents_finish"
    if len(state["attempts"]) > settings.crag_max_retries:
        return "documents_finish"
    if len(state["attempts"]) >= 2:  # the rewrite brought back the same chunks: another won't help
        ids = [[h["payload"].get("chunk_id") or (h["payload"]["doc_id"], h["payload"].get("chunk_index")) for h in a["hits"]]
               for a in state["attempts"][-2:]]
        if ids[0] == ids[1]:
            return "documents_finish"
    return "documents_rewrite"


def n_documents_rewrite(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    prev = [a["query"] for a in state["attempts"]]
    n = len(state["attempts"]) + 1
    with stage("agent.documents.rewrite", input=state["resolved"], attempt=n) as s:
        q, method, info = crag.rewrite(state.get("doc_question") or state["resolved"], n, prev, pr)
        s.note(method=method, query=q, previous_verdict=state["attempts"][-1]["verdict"], **info)
        s.set_output(q)
    attempts = list(state["attempts"])
    attempts[-1] = {**attempts[-1], "rewrite_next": {"method": method, "query": q, **info}}
    return {"doc_query": q, "attempts": attempts}


_RANK = {"correct": 3, "ambiguous": 2, "refused": 1, "incorrect": 0, None: 0}


def n_documents_finish(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    attempts = state["attempts"]
    best = max(attempts, key=lambda a: (_RANK[a["verdict"]], max(a["grades"] or [0.0]), -a["n"]))
    with stage("agent.documents.generate", input=state["resolved"], attempt=best["n"]) as s:
        hits = all_hits = [_hit(h) for h in best["hits"]]
        if best["verdict"] in ("correct", "ambiguous") and not best["refused"]:
            if best["grades"]:  # refine: drop chunks graded irrelevant, keep at least 3
                keep = [h for h, g in zip(hits, best["grades"]) if g >= settings.crag_bad]
                hits = keep if len(keep) >= 3 else hits[: max(3, len(keep))]
            relevant = hits[: settings.max_context_chunks]
        else:
            relevant = []
        dropped = []
        if relevant:  # phase 5: drop chunks that carry instructions (indirect prompt injection)
            with stage("guardrails.context") as gs:
                relevant, dropped = guardrails.check_context(relevant)
                gs.note(checked=len(relevant) + len(dropped), dropped=dropped)
                if dropped:
                    gs.status = "blocked"
        degraded = []
        if not relevant:
            text = best.get("refusal_text") or DONT_KNOW
            gen = GenResult(text, [], "none", "", knows=False)
            s.status = "skipped"
        else:
            impl = primary_generator()
            try:
                gen = impl.generate(state.get("doc_question") or state["resolved"], relevant)
            except Exception as e:
                s.status = "fallback"; s.note(llm_error=f"{type(e).__name__}: {e}"[:200])
                gen = fallback_generator().generate(state.get("doc_question") or state["resolved"], relevant)
                degraded.append(f"answer: every model failed, extractive answer used ({type(e).__name__})")
            if not gen.knows or not gen.answer:
                gen = GenResult(DONT_KNOW, [], gen.backend, gen.model, knows=False)
        cited = gen.cited or ([] if not gen.knows else list(range(1, min(3, len(relevant)) + 1)))
        citations = [{**rag._citation(n, relevant[n - 1]), "source": "documents"} for n in cited]
        topic = relevant[0].payload.get("topic") if relevant else None
        s.note(chosen_attempt=best["n"], verdict=best["verdict"], generator=gen.backend, knows=gen.knows,
               citations=len(citations), attempts=len(attempts))
        s.set_output(gen.answer)
    docs = {"answer": gen.answer, "knows": gen.knows, "citations": citations, "attempt": best["n"],
            "verdict": best["verdict"], "retrieval": best["retrieval"], "generator": {"backend": gen.backend, "model": gen.model},
            "retrieved": [{"doc_id": h.doc_id, "ref_no": h.payload["ref_no"], "page": h.payload["page"],
                           "paragraph": h.payload.get("paragraph"), "status": h.status, "tenant_id": h.payload.get("tenant_id"),
                           "score": h.score, "scores": h.scores} for h in all_hits],
            "context_chunks": len(relevant), "context": [h.payload.get("text", "") for h in relevant],
            "context_labeled": [rag.context_text(h.payload) for h in relevant],
            "context_doc_ids": [h.doc_id for h in relevant],
            "context_dropped": dropped}
    tname = None
    if topic:
        try:  # topic names are the same in every backend: read them from the in-memory graph
            tname = kg.memory_backend().nodes.get(f"topic:{topic}", {}).get("name")
        except Exception:
            tname = None
    models = dict(state.get("models") or {})
    models["documents"] = {"provider": gen.backend, "model": gen.model,
                           "fallbacks": (gen.usage or {}).get("fallbacks", [])}
    return {"docs": docs, "pending": _pop(state, "documents"), "topic": topic, "topic_name": tname or topic,
            "degraded": _degraded(state, *degraded), "models": models}


def n_sql(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    with stage("agent.sql", input=state["resolved"]) as s:
        g = state.get("graph") or {}
        named = (g.get("detail") or {}).get("tenants") or []
        if named and not pr.system and all(t["tenant_id"] != str(pr.tenant_id) for t in named):
            # the question is about another bank's data: don't query, say why
            names = ", ".join(t["name"] for t in named)
            res = sql_tool.SqlResult(False, refused="other_tenant",
                                     detail=f"the question is about {names}; you can only query {pr.tenant_name or 'your own bank'}'s data")
            s.status = "skipped"
        else:
            res = sql_tool.answer(state["resolved"], pr, llm=agent_llm())
        s.note(ok=res.ok, template=res.template, refused=res.refused, backend=res.backend)
    deg = ["sql: the database is unavailable"] if res.refused == "unavailable" else []
    return {"sql": res.public(), "pending": _pop(state, "sql"), "degraded": _degraded(state, *deg)}


SYNTH_SYSTEM = """You answer a banking compliance question from three kinds of evidence: facts from a knowledge
graph of circulars, results of a database query over the user's own bank, and numbered document passages.
Use only this evidence. Cite passages as [n]. Say plainly when a source could not be used. Be concise."""


def n_synthesize(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    plan = state.get("plan") or {}
    docs, g, sq = state.get("docs"), state.get("graph"), state.get("sql")
    models = dict(state.get("models") or {})
    degraded = []
    with stage("agent.synthesize", input=state["resolved"]) as s:
        parts, knows = [], False
        if plan.get("routes") == ["documents"] and docs:
            answer, knows = docs["answer"], docs["knows"]
            method = "documents"
        else:
            llm = agent_llm()
            method = "compose"
            if llm is not None:
                try:
                    ev = []
                    if g and g.get("found"):
                        ev.append("Knowledge graph:\n" + "\n".join(g["facts"]))
                    if sq:
                        ev.append("Database (your bank only):\n" + ("\n".join(sq["facts"]) if sq["ok"]
                                                                     else f"not available: {sq['detail']}"))
                    if docs and docs.get("knows"):
                        ev.append("Documents answer:\n" + docs["answer"])
                    answer = llm.chat(SYNTH_SYSTEM, "\n\n".join(ev) + f"\n\nQuestion: {state['resolved']}", 500)
                    knows, method = bool(ev), "llm"
                    if getattr(llm, "last", None) is not None:
                        models["synthesis"] = {"provider": llm.last.provider, "model": llm.last.model,
                                               "fallbacks": [p for p, _ in llm.last.fallbacks]}
                except Exception as e:
                    s.status = "fallback"; s.note(llm_error=f"{type(e).__name__}: {e}"[:200])
                    answer = None
                    degraded.append(f"synthesis: every model failed, answer composed without an LLM ({type(e).__name__})")
            if method != "llm" or not answer:
                if g and g.get("found"):
                    parts.append("From the knowledge graph: " + " ".join(g["facts"]))
                    knows = True
                elif g and g.get("intent") == "not_visible":
                    parts.append(" ".join(g["facts"]))
                if docs:
                    if docs["knows"]:
                        parts.append("From the documents: " + docs["answer"])
                        knows = True
                    elif not parts:
                        parts.append(docs["answer"])
                if sq:
                    if sq["ok"]:
                        parts.append("From your bank's data: " + " ".join(sq["facts"]))
                        knows = True
                    else:
                        parts.append(f"I couldn't use the bank's data: {sq['detail']}.")
                answer = "\n\n".join(parts) or DONT_KNOW
        # phase 5: output guard (citations, grounding against the passages and facts, PII)
        facts = list((g or {}).get("facts") or []) + list((sq or {}).get("facts") or [])
        with stage("guardrails.output", input=answer) as gs:
            dec = output_guard(answer, knows, list((docs or {}).get("context") or []), facts)
            gs.note(action=dec.action, reason=dec.reason, grounded_share=dec.grounded_share,
                    unsupported=[x.text[:160] for x in dec.sentences if not x.supported], pii=dec.pii,
                    removed_citations=dec.removed_citations)
            if dec.action == "refuse":
                gs.status = "blocked"
            elif dec.action in ("rewrite", "flag"):
                gs.status = "fallback"
        answer, knows = dec.answer, dec.knows
        guard = {"output": dec.public(), "context_dropped": (docs or {}).get("context_dropped") or []}
        cits = list((docs or {}).get("citations") or [])
        n0 = len(cits)
        if g and g.get("found"):
            for i, d in enumerate(g["docs"][:8], 1):
                cits.append({"n": n0 + i, "source": "graph", "doc_id": d["doc_id"], "ref_no": d["ref_no"],
                             "title": d["title"], "status": d["status"], "doc_type": d.get("doc_type"),
                             "issue_date": d.get("issue_date"), "private": d.get("private", False),
                             "tenant_id": d.get("tenant_id")})
        s.note(method=method, knows=knows, citations=len(cits), guard=dec.action)
        s.set_output(answer)
    return {"answer": answer, "knows": knows, "citations": cits, "guard": guard, "models": models,
            "degraded": _degraded(state, *degraded)}


def n_save(state: AgentState, config) -> dict:
    pr, c = _ctx(config)
    turn = memory.turn_record(state["question"], state["resolved"],
                              {"answer": state.get("answer"), "citations": state.get("citations"),
                               "plan": state.get("plan"), "topic": state.get("topic"),
                               "topic_name": state.get("topic_name"), "trace_id": c.get("trace", {}).get("trace_id")})
    hist = (list(state.get("history") or []) + [turn])[-settings.memory_turns:]
    return {"history": hist}


# ---------------------------------------------------------------- the graph

def build():
    g = StateGraph(AgentState)
    for name, fn in [("memory", n_memory), ("route", n_route), ("graph", n_graph),
                     ("documents_retrieve", n_documents_retrieve), ("documents_grade", n_documents_grade),
                     ("documents_rewrite", n_documents_rewrite), ("documents_finish", n_documents_finish),
                     ("sql", n_sql), ("synthesize", n_synthesize), ("save", n_save),
                     ("cache_lookup", n_cache_lookup), ("cache_store", n_cache_store)]:
        g.add_node(name, fn)
    tools = {"graph": "graph", "documents_retrieve": "documents_retrieve", "sql": "sql", "synthesize": "synthesize"}
    g.add_edge(START, "memory")
    g.add_edge("memory", "cache_lookup")
    g.add_conditional_edges("cache_lookup", after_cache, {"save": "save", "route": "route"})
    g.add_conditional_edges("route", next_tool, tools)
    g.add_conditional_edges("graph", next_tool, tools)
    g.add_conditional_edges("documents_retrieve", after_retrieve, {"documents_finish": "documents_finish",
                                                                    "documents_grade": "documents_grade"})
    g.add_conditional_edges("documents_grade", after_grade, {"documents_finish": "documents_finish",
                                                              "documents_rewrite": "documents_rewrite"})
    g.add_edge("documents_rewrite", "documents_retrieve")
    g.add_conditional_edges("documents_finish", next_tool, tools)
    g.add_conditional_edges("sql", next_tool, tools)
    g.add_edge("synthesize", "cache_store")
    g.add_edge("cache_store", "save")
    g.add_edge("save", END)
    return g.compile(checkpointer=MemorySaver())


_APP = None


def app():
    global _APP
    if _APP is None:
        _APP = build()
    return _APP


def thread_id(pr: Principal, conversation_id: str) -> str:
    return f"{pr.tenant_id}:{pr.user_id}:{conversation_id}"


def history(pr: Principal, conversation_id: str) -> list:
    snap = app().get_state({"configurable": {"thread_id": thread_id(pr, conversation_id)}})
    return list((snap.values or {}).get("history") or []) if snap else []


def run(question: str, principal: Principal | None = None, conversation_id: str | None = None,
        version: str | None = None, as_of: str | None = None, top_k: int | None = None,
        routes: list[str] | None = None, audit_log: bool | None = None, use_cache: bool = True,
        include_context: bool = False) -> dict:
    """Run one turn of the agent. The single entry point for the API, the eval and the tests.
    Phase 6: the turn is recorded once (metrics, cost ledger, online sample); include_context=True adds
    the passages and facts the answer was given (`context`, `context_doc_ids`) for the answer eval."""
    pr = principal or Principal.system_principal()
    conv = conversation_id or uuid.uuid4().hex[:12]
    audit_log = (not pr.system) if audit_log is None else audit_log
    trace_id = start_trace(tenant_id=pr.tenant_id, user_id=pr.user_id, role=pr.role, kind="agent",
                           conversation_id=conv)
    t0 = time.perf_counter()
    # phase 5: input guardrails before anything else; from here on only the masked question is used
    with stage("guardrails.input") as gs:
        dec = guardrails.check_input(question, pr)
        gs.input = dec.question[:300]
        gs.note(**dec.public())
        if not dec.allowed:
            gs.status = "blocked"
    question = dec.question
    if not dec.allowed:
        res = blocked_result(dec, pr, trace_id, conv, t0, audit_log, kind="agent")
        recorder.record_answer(res, pr, "agent", None)
        return res
    with stage("agent", input=question) as root:
        cfg = {"configurable": {"thread_id": thread_id(pr, conv), "principal": pr, "trace": snapshot(),
                                "version": version, "as_of": as_of, "top_k": top_k, "force_routes": routes,
                                "no_cache": not use_cache},
               "recursion_limit": 40}
        out = app().invoke({**PER_TURN, "question": question}, cfg)
        root.note(routes=out["plan"].get("routes"), knows=out["knows"], attempts=len(out.get("attempts") or []),
                  follow_up=out["memory"].get("follow_up"), cache_hit=(out.get("cache") or {}).get("hit"),
                  degraded=out.get("degraded"))
        root.set_output(out["answer"])
    attempts = [{"n": a["n"], "query": a["query"], "verdict": a["verdict"], "grader": a["grader"],
                 "best_grade": max(a["grades"] or [0.0]), "fast_path": a.get("fast_path", False),
                 "refused": a["refused"], "reason": a["reason"],
                 "top": [(h["payload"]["doc_id"], g) for h, g in zip(a["hits"][:3], (a["grades"] or [None] * 3)[:3])],
                 "rewrite_next": a.get("rewrite_next")} for a in out.get("attempts") or []]
    guard = dict(out.get("guard") or {})
    guard["input"] = dec.public()
    docs = out.get("docs") or {}
    result = {
        "trace_id": trace_id, "conversation_id": conv, "question": question, "resolved_question": out["resolved"],
        "answer": out["answer"], "knows": out["knows"], "citations": out["citations"],
        "plan": out["plan"], "memory": out["memory"], "crag": {"attempts": attempts,
                                                               "chosen": docs.get("attempt"),
                                                               "max_retries": settings.crag_max_retries},
        "graph": out.get("graph"), "sql": out.get("sql"),
        "retrieval": docs.get("retrieval"), "retrieved": docs.get("retrieved", []),
        "generator": docs.get("generator"), "topic": out.get("topic"), "user": pr.public(),
        "guardrails": guard, "cache": out.get("cache") or {}, "models": out.get("models") or {},
        "degraded": out.get("degraded") or [], "request_id": current_request_id(),
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    if audit_log:
        sq = out.get("sql") or {}
        audit.write("agent_query", trace_id=trace_id, conversation_id=conv, user_id=pr.user_id, user_name=pr.name,
                    tenant_id=pr.tenant_id, role=pr.role, question=question, resolved_question=out["resolved"],
                    routes=out["plan"].get("routes"), attempts=len(attempts),
                    returned_doc_ids=list(dict.fromkeys(h["doc_id"] for h in result["retrieved"])),
                    cited_doc_ids=list(dict.fromkeys(c["doc_id"] for c in result["citations"] if c.get("doc_id"))),
                    graph_intent=(out.get("graph") or {}).get("intent"),
                    sql_template=sq.get("template"), sql_refused=sq.get("refused"),
                    sql_tables=sorted({t for q in sq.get("queries", []) for t in q.get("tables", [])}),
                    knows=out["knows"], cache_hit=result["cache"].get("hit"), degraded=result["degraded"],
                    output_guard=(guard.get("output") or {}).get("action"), latency_ms=result["latency_ms"])
        if (guard.get("output") or {}).get("action") == "refuse":
            audit.write("guardrail_block", stage="output", reason="ungrounded", trace_id=trace_id, user_id=pr.user_id,
                        tenant_id=pr.tenant_id, role=pr.role, question=question,
                        unsupported=(guard.get("output") or {}).get("unsupported"))
    ctx = list(docs.get("context_labeled") or []) + list((out.get("graph") or {}).get("facts") or []) + \
        list((out.get("sql") or {}).get("facts") or [])
    recorder.record_answer(result, pr, "agent", None if (result["cache"] or {}).get("hit") else ctx)
    if include_context:
        result["context"] = ctx
        result["context_doc_ids"] = list(docs.get("context_doc_ids") or []) + \
            [None] * (len(ctx) - len(docs.get("context_doc_ids") or []))
    return result


def blocked_result(dec, pr: Principal, trace_id: str, conv: str | None, t0: float, audit_log: bool, kind: str) -> dict:
    """The answer for a question the input guard blocked (nothing else ran), audited."""
    if audit_log or dec.reason in ("injection", "abuse"):
        audit.write("guardrail_block", stage="input", reason=dec.reason, trace_id=trace_id, user_id=pr.user_id,
                    tenant_id=pr.tenant_id, role=pr.role, question=dec.question, endpoint=kind,
                    injection_score=round(dec.injection_score, 2), matched=dec.matched)
    return {"trace_id": trace_id, "conversation_id": conv, "question": dec.question, "resolved_question": dec.question,
            "answer": dec.message, "knows": False, "citations": [], "blocked": True,
            "plan": {"routes": [], "fast": False, "source": "guardrails", "reasons": [f"blocked: {dec.reason}"]},
            "memory": {}, "crag": {"attempts": [], "chosen": None, "max_retries": settings.crag_max_retries},
            "graph": None, "sql": None, "retrieval": {"mode": None, "reranker": None, "refused": True,
                                                       "reason": f"blocked_{dec.reason}", "known_ids": [], "unknown_ids": [],
                                                       "version": {}},
            "retrieved": [], "generator": {"backend": "none", "model": ""}, "topic": None, "user": pr.public(),
            "guardrails": {"input": dec.public()}, "cache": {}, "models": {}, "degraded": [],
            "request_id": current_request_id(), "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
