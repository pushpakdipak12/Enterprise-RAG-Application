"""The answer pipeline. Each step runs inside a tracing stage, so every answer
has a trace_id whose spans show latency, scores and which step failed."""
from __future__ import annotations
import time

from .config import settings
from .generation.base import DONT_KNOW, GenResult
from .generation.factory import primary_generator, fallback_generator
from .retrieval import retriever
from . import cache, resilience
from .safety import guardrails
from .security import audit
from .security.principal import Principal
from .tracing import current_request_id, start_trace, stage
from .observability import recorder


def context_text(p: dict) -> str:
    """A passage as the answer saw it, with its document's reference number and title (for scoring)."""
    head = " ".join(x for x in (f"[{p.get('ref_no')}]" if p.get("ref_no") else "", p.get("title") or "",
                                f"(issued {p['issue_date']})" if p.get("issue_date") else "") if x)
    return (head + "\n" if head else "") + (p.get("text") or "")


def _citation(n: int, h) -> dict:
    p = h.payload
    return {
        "n": n, "doc_id": p["doc_id"], "ref_no": p["ref_no"], "title": p["title"],
        "doc_type": p["doc_type"], "issue_date": p["issue_date"], "status": h.status or p["status"],
        "page": p["page"], "paragraph": p.get("paragraph"), "section": p.get("section"),
        "score": h.score, "snippet": p["text"][:400],
        "tenant_id": p.get("tenant_id"), "private": p.get("private", False),
        "superseded_by_ref": p.get("superseded_by_ref"), "superseded_on": p.get("superseded_on"),
    }


def _refusal(r) -> str:
    """'I don't know', plus why: an unknown reference number (and where it is mentioned, if the
    user may read that), a document the role may not read, a superseded circular."""
    if r.reason == "no_access":
        return "I can't search any documents with your role. Ask your administrator for document access."
    if r.reason == "not_permitted":
        refs = ", ".join(raw for raw, _ in r.forbidden_ids)
        return f"I can't answer that: {refs} is not available to your role."
    if r.reason == "superseded_reference":
        parts = [f"{raw} was superseded by {by} on {on}." if by else f"{raw} is no longer in force."
                 for raw, _, by, on in r.superseded_ids]
        return ("I don't know from the documents in force. " + " ".join(parts) +
                " Ask with version 'all', or an as-of date before then, to see the old text.")
    if r.reason != "unknown_reference":
        return DONT_KNOW
    from .retrieval.ids import default_index
    labels = default_index().labels
    parts = []
    for raw, mentioned_in in r.unknown_ids:
        if mentioned_in:
            parts.append(f"{raw} is not in the indexed documents; it is only mentioned in "
                         + "; ".join(labels.get(d, d) for d in mentioned_in[:3]) + ".")
        else:
            parts.append(f"No document with reference {raw} is in the indexed documents.")
    return "I don't know. " + " ".join(parts)


def answer(question: str, top_k: int | None = None, principal: Principal | None = None,
           filters: dict | None = None, mode: str | None = None, version: str | None = None,
           as_of: str | None = None, audit_log: bool | None = None, use_cache: bool = True,
           include_context: bool = False) -> dict:
    """The single entry point (API, eval, a phase 4 supervisor node). `principal` decides what can
    be retrieved; without one the system principal (shared corpus) is used and nothing is audited.
    Phase 5: input guard first (the masked question is used from then on), then the answer cache,
    the context guard before generation and the output guard after it.
    Phase 6: every answer is recorded once (metrics, cost ledger, online sample: observability.recorder);
    include_context=True adds the passages the answer was given (`context`, `context_doc_ids`) for the eval."""
    pr = principal or Principal.system_principal()
    audit_log = (not pr.system) if audit_log is None else audit_log
    trace_id = start_trace(tenant_id=pr.tenant_id, user_id=pr.user_id, role=pr.role, kind="ask")
    t0 = time.perf_counter()
    with stage("guardrails.input") as gs:
        dec = guardrails.check_input(question, pr)
        gs.input = dec.question[:300]
        gs.note(**dec.public())
        if not dec.allowed:
            gs.status = "blocked"
    question = dec.question
    if not dec.allowed:
        from .agent.supervisor import blocked_result
        out = blocked_result(dec, pr, trace_id, None, t0, audit_log, kind="ask")
        out.pop("conversation_id", None)
        recorder.record_answer(out, pr, "ask", None)
        return out
    k = top_k or settings.top_k
    ck, parts = cache.answer_key("ask", question, pr, top_k=k, mode=mode or settings.retrieval_mode,
                                 version=version or settings.version_mode, as_of=as_of, filters=filters or {})
    cached = cache.get_answer(ck, parts) if use_cache else None
    if cached:
        res = {kk: v for kk, v in cached.items() if not kk.startswith("_")}
        res.update({"cache": {"hit": True, "backend": cache.backend().name, "key": ck[-12:],
                              "age_s": round(time.time() - cached.get("_stored_at", time.time()), 1),
                              "original_trace_id": cached.get("trace_id")},
                    "trace_id": trace_id, "question": question, "request_id": current_request_id(),
                    "user": pr.public(), "latency_ms": round((time.perf_counter() - t0) * 1000, 1)})
        if audit_log:
            audit.write("query", trace_id=trace_id, user_id=pr.user_id, user_name=pr.name, tenant_id=pr.tenant_id,
                        role=pr.role, question=question, cache_hit=True,
                        cited_doc_ids=list(dict.fromkeys(c["doc_id"] for c in res.get("citations", []))),
                        knows=res.get("knows"), latency_ms=res["latency_ms"])
        recorder.record_answer(res, pr, "ask", None)
        return res
    degraded, dropped = [], []
    with stage("request", input=question) as root:
        with stage("retrieval", input=question) as s:
            try:
                r = retriever.retrieve(question, k, filters=filters, mode=mode, principal=pr,
                                       version=version, as_of=as_of)
            except (resilience.BreakerOpen, resilience.DependencyError) as e:
                s.status = "error"; s.note(reason=str(e)[:300])
                audit.write("dependency_unavailable", dependency="qdrant", trace_id=trace_id, user_id=pr.user_id,
                            tenant_id=pr.tenant_id, role=pr.role, reason=str(e)[:200])
                raise
            hits = r.hits
            relevant = [] if r.refused else hits[: settings.max_context_chunks]
            s.note(mode=r.mode, reranker=r.reranker, top_k=k, hits=len(hits), refused=r.refused,
                   reason=r.reason, known_ids=[x for x, _ in r.known_ids],
                   unknown_ids=[x for x, _ in r.unknown_ids])
            s.set_output([(h.doc_id, h.payload.get("paragraph"), h.score) for h in hits])

        if relevant:
            with stage("guardrails.context") as gs:
                relevant, dropped = guardrails.check_context(relevant)
                gs.note(checked=len(relevant) + len(dropped), dropped=dropped)
                if dropped:
                    gs.status = "blocked"
        if not relevant:
            with stage("generation.skipped") as s:
                s.status = "skipped"; s.note(reason=r.reason or "no passage above the relevance threshold")
            gen = GenResult(_refusal(r), [], "none", "", knows=False)
        else:
            gen_impl = primary_generator()
            try:
                with stage(f"generate.{gen_impl.name}", input=question) as s:
                    gen = gen_impl.generate(question, relevant)
                    s.note(model=gen.model, provider=gen.backend, cited=gen.cited, **gen.usage)
                    s.set_output(gen.answer)
            except Exception as e:
                fb = fallback_generator()
                with stage(f"generate.{fb.name}", input=question) as s:
                    s.status = "fallback"; s.note(reason=f"{type(e).__name__}: {e}"[:300])
                    gen = fb.generate(question, relevant)
                    s.set_output(gen.answer)
                degraded.append(f"answer: the model failed, extractive answer used ({type(e).__name__})")
            if not gen.knows or not gen.answer:
                gen.answer, gen.cited, gen.knows = DONT_KNOW, [], False

        with stage("guardrails.output", input=gen.answer) as gs:
            od = guardrails.check_output(gen.answer, gen.knows, [h.payload.get("text", "") for h in relevant])
            gs.note(action=od.action, reason=od.reason, grounded_share=od.grounded_share, pii=od.pii,
                    unsupported=[x.text[:160] for x in od.sentences if not x.supported],
                    removed_citations=od.removed_citations)
            gs.status = {"refuse": "blocked", "rewrite": "fallback", "flag": "fallback"}.get(od.action, "ok")
            gen.answer, gen.knows = od.answer, od.knows
            if od.action == "refuse":
                gen.cited = []
            elif od.action == "rewrite":
                from .generation.base import parse_citations
                gen.cited = [n for n in gen.cited if n in parse_citations(od.answer, len(relevant))] or gen.cited

        with stage("citations") as s:
            cited = gen.cited or ([] if not gen.knows else list(range(1, min(3, len(relevant)) + 1)))
            citations = [_citation(n, relevant[n - 1]) for n in cited]
            s.note(count=len(citations))

        result = {
            "trace_id": trace_id,
            "question": question,
            "answer": gen.answer,
            "knows": gen.knows,
            "citations": citations,
            "retrieved": [{"doc_id": h.doc_id, "ref_no": h.payload["ref_no"], "page": h.payload["page"],
                           "paragraph": h.payload.get("paragraph"), "status": h.status or h.payload.get("status"),
                           "tenant_id": h.payload.get("tenant_id"), "revision": h.payload.get("revision"),
                           "score": h.score, "scores": h.scores} for h in hits],
            "retrieval": {"mode": r.mode, "reranker": r.reranker, "refused": r.refused, "reason": r.reason,
                          "known_ids": r.known_ids, "unknown_ids": r.unknown_ids,
                          "version": r.version.public()},
            "user": pr.public(),
            "generator": {"backend": gen.backend, "model": gen.model,
                          "fallbacks": (gen.usage or {}).get("fallbacks", [])},
            "guardrails": {"input": dec.public(), "output": od.public() if relevant else None,
                           "context_dropped": dropped},
            "degraded": degraded, "request_id": current_request_id(),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
        skip = ("degraded: " + "; ".join(degraded)) if degraded else (
            "the output guard refused the answer" if relevant and od.action == "refuse" else None)
        where = cache.put_answer(ck, {kk: v for kk, v in result.items() if kk not in ("user", "latency_ms")}, skip) if use_cache else None
        result["cache"] = {"hit": False, "backend": cache.backend().name, "key": ck[-12:], "stored": where is not None,
                           "skip_reason": skip} if use_cache else {"hit": False, "used": False}
        root.note(knows=gen.knows, citations=len(citations), version=r.version.public())
        root.set_output(gen.answer)
    if audit_log:
        audit.write("query", trace_id=trace_id, user_id=pr.user_id, user_name=pr.name, tenant_id=pr.tenant_id,
                    role=pr.role, question=question, version=r.version.public(),
                    returned_doc_ids=list(dict.fromkeys(h.doc_id for h in hits)),
                    cited_doc_ids=list(dict.fromkeys(c["doc_id"] for c in citations)),
                    refused=r.refused, reason=r.reason, knows=gen.knows, cache_hit=False, degraded=degraded,
                    latency_ms=result["latency_ms"])
        if relevant and od.action == "refuse":
            audit.write("guardrail_block", stage="output", reason="ungrounded", trace_id=trace_id, user_id=pr.user_id,
                        tenant_id=pr.tenant_id, role=pr.role, question=question,
                        unsupported=[x.text[:160] for x in od.sentences if not x.supported])
    ctx = [context_text(h.payload) for h in relevant]
    recorder.record_answer(result, pr, "ask", ctx)
    if include_context:
        result["context"], result["context_doc_ids"] = ctx, [h.doc_id for h in relevant]
    return result
