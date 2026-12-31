"""The dashboard's Evaluation tab: offline test-set runs and live metrics from real questions, side by side.

    offline()                      saved eval runs, newest per question set, plus history
        answers    EVAL_RUNS_DIR/answers-*.json   (scripts/eval_answers.py): generation metrics
                   (faithfulness, answer relevance, context precision and recall, answer correctness,
                   refusal accuracy, false refusals), hallucination rate, routing accuracy of the run's
                   routes, latency p50/p95, cost, and who wrote the answers (a real model or the
                   extractive fallback). A --live run's headline numbers are the model's answers only.
        retrieval  EVAL_RUNS_DIR/retrieval/*.json (scripts/eval_retrieval.py): recall@k, all@6, MRR@10,
                   exact-ID hit, in-force first, no-answer refused, false refusals. Older runs saved only
                   as data/eval_<mode>[-<set>].json are read too, marked "older file".
        routing    EVAL_RUNS_DIR/routing/*.json   (scripts/eval_agent.py): routing accuracy per category,
                   the routing hold-out, retrieval through the agent, graph, SQL and follow-up checks.
                   Older data/eval_agent[-<set>].json files are read too.
    live(t, hours, user_id)        the same kinds of numbers from the questions this bank asked in the
                   last `hours` (traces + cost ledger + feedback + scored live samples), per hour or day,
                   the answer and embedding cache (Redis or memory), and the latest questions.

Offline runs use the shared synthetic RBI test sets, so every bank sees the same offline numbers. Live
numbers are this bank's only (tenant id of the verified user). Nothing is estimated or filled in: a
metric with no data is None and the page shows a dash.
"""
from __future__ import annotations
import json, math, re, threading, time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from ..config import settings
from ..evaluation import route_ok
from ..observability import opsdb
from ..quality import runs as eval_runs
from . import traceindex
from .traceindex import NO_LLM, USER_KINDS, answered_by, latency

GEN_METRICS = ("faithfulness", "answer_relevance", "context_precision", "context_recall", "answer_correctness",
               "refusal_accuracy", "false_refusal_rate")
RET_METRICS = ("recall@1", "recall@3", "recall@6", "recall@10", "all@6", "mrr@10", "exact_id_hit", "in_force_first",
               "refused", "false_refusals", "answerable", "no_answer_n")
SET_NAMES = {"test": "test128", "holdout": "holdout30"}
FALLBACK_NAMES = {"extractive", "composed", "none", "fallback"}


def pct(values, p: float):
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    k = max(0, min(len(v) - 1, math.ceil(p / 100 * len(v)) - 1))
    return round(v[k], 1)


def _rate(a, b):
    return round(a / b, 4) if b else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


# ------------------------------------------------------------------ reading run files (cached by mtime)

_LOCK = threading.Lock()
_CACHE: dict[str, tuple] = {}


def _load(p: Path) -> dict | None:
    try:
        st = p.stat()
    except OSError:
        return None
    key = (st.st_size, st.st_mtime_ns)
    with _LOCK:
        hit = _CACHE.get(str(p))
        if hit and hit[0] == key:
            return hit[1]
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    with _LOCK:
        _CACHE[str(p)] = (key, d)
    return d


# ------------------------------------------------------------------ offline: answer runs

def _answer_run(p: Path) -> dict | None:
    r = _load(p)
    if not isinstance(r, dict) or "summary" not in r:
        return None
    rows = r.get("rows") or []
    live_mode = r.get("mode") == "live"
    who = r.get("answered_by") or {}
    if not who:   # runs from before 2026-12-28 have only the generator name per row
        who = dict(r.get("generators") or {})
    real = {k: v for k, v in who.items() if not any(f in str(k).lower() for f in FALLBACK_NAMES)}
    model_answers = r.get("model_answers") if r.get("model_answers") is not None else sum(real.values())
    use_model = bool(live_mode and r.get("summary_model"))
    summ = (r.get("summary_model") if use_model else r.get("summary")) or {}
    if use_model:
        sel = [x for x in rows if x.get("live_llm") or (x.get("scores") or {}).get("expects_refusal")]
    else:
        sel = rows
    faith = [(x.get("scores") or {}).get("faithfulness") for x in sel]
    faith = [f for f in faith if f is not None]
    routed = [x for x in rows if x.get("routes") is not None and x.get("category")]
    rcat = defaultdict(lambda: [0, 0])
    for x in routed:
        ok = route_ok(x["category"], x["routes"])
        rcat[x["category"]][0] += ok
        rcat[x["category"]][1] += 1
    lats = [x.get("latency_ms") for x in sel]
    cost = sum(float(x.get("cost_usd") or 0) for x in rows)
    f = summ.get("faithfulness")
    return {
        "set": r.get("set"), "judge": r.get("judge"), "judge_note": r.get("judge_note"), "mode": r.get("mode") or "standard",
        "endpoint": r.get("endpoint"), "ts": r.get("ts"), "file": p.name, "questions": len(rows) or summ.get("n"),
        "answered_by": who, "model_answers": model_answers,
        "fallback_answers": r.get("fallback_answers") if r.get("fallback_answers") is not None
        else sum(v for k, v in who.items() if k not in real and k != "none"),
        "fallback_share": r.get("fallback_share"), "valid_for_model_metrics": r.get("valid_for_model_metrics"),
        "real_model": bool(model_answers),
        "headline": "model answers only" if use_model else ("all answers" if model_answers else
                                                            "extractive fallback answers (no LLM)"),
        "metrics": {m: summ.get(m) for m in GEN_METRICS},
        "metrics_n": {m: summ.get(m + "_n") for m in GEN_METRICS if summ.get(m + "_n") is not None},
        "metrics_fallback": {m: (r.get("summary_fallback") or {}).get(m) for m in GEN_METRICS}
        if r.get("summary_fallback") else None,
        "hallucination_rate": round(1 - f, 4) if isinstance(f, (int, float)) else None,
        "answers_with_unsupported_claim": _rate(sum(x < 1 for x in faith), len(faith)),
        "routing": {"ok": sum(v[0] for v in rcat.values()), "n": len(routed),
                    "accuracy": _rate(sum(v[0] for v in rcat.values()), len(routed)),
                    "by_category": {c: {"ok": v[0], "n": v[1]} for c, v in sorted(rcat.items())}} if routed else None,
        "latency_ms_p50": pct(lats, 50), "latency_ms_p95": pct(lats, 95),
        "cost_usd": round(cost, 6), "cost_per_question_usd": round(cost / len(rows), 8) if rows else None,
        "llm_calls": sum(int(x.get("llm_calls") or 0) for x in rows),
        "by_category": r.get("by_category_model") if use_model and r.get("by_category_model") else r.get("by_category"),
        "gate": {"ok": (r.get("comparison") or {}).get("ok"), "failures": (r.get("comparison") or {}).get("failures")}
        if r.get("comparison") else None,
    }


# ------------------------------------------------------------------ offline: retrieval and routing runs

_LEGACY_RET = re.compile(r"^eval_(dense|sparse|hybrid)(?:-(holdout|holdout120))?\.json$")
_LEGACY_AGENT = re.compile(r"^eval_agent(?:-(holdout120))?\.json$")


def _retrieval_runs() -> list[dict]:
    out = []
    for p in eval_runs.list_kind("retrieval"):
        r = _load(p)
        if isinstance(r, dict) and r.get("metrics"):
            out.append({**{k: r.get(k) for k in ("set", "mode", "ts", "questions", "principal", "version", "embedder",
                                                  "reranker", "reranker_model", "ms_per_question")},
                        "metrics": {k: r["metrics"].get(k) for k in RET_METRICS},
                        "by_category": r["metrics"].get("by_category"), "file": p.name, "source": "run"})
    saved = [(o["set"], o["mode"], o["ts"] or 0) for o in out]
    d = settings.data_dir
    for p in sorted(d.glob("eval_*.json")) if d.exists() else []:
        m = _LEGACY_RET.match(p.name)
        if not m:
            continue
        set_name = SET_NAMES.get(m.group(2) or "test", m.group(2))
        ts = p.stat().st_mtime
        # the script writes this file and a saved run together: count that run once
        if any(s == set_name and md == m.group(1) and abs(t - ts) < 900 for s, md, t in saved):
            continue
        r = _load(p)
        if not isinstance(r, dict) or not r.get("metrics"):
            continue
        out.append({"set": set_name, "mode": m.group(1), "ts": ts, "questions": len(r.get("records") or []),
                    "principal": "system principal", "version": None, "embedder": None, "reranker": None,
                    "reranker_model": None, "ms_per_question": None,
                    "metrics": {k: r["metrics"].get(k) for k in RET_METRICS}, "by_category": r["metrics"].get("by_category"),
                    "file": p.name, "source": "older file"})
    return sorted(out, key=lambda o: o["ts"] or 0)


def _routing_from(r: dict) -> dict:
    ro = r.get("routing") or {}
    acc = ro.get("accuracy")
    if acc is None and ro.get("n"):
        acc = round((ro.get("ok", ro.get("total")) or 0) / ro["n"], 4)
    docs = r.get("documents") or {}
    return {"routing": {"ok": ro.get("ok", ro.get("total")), "n": ro.get("n"), "accuracy": acc,
                        "by_category": ro.get("by_category"), "holdout": ro.get("holdout"),
                        "misses": (ro.get("misses") or [])[:20], "router": r.get("router") or ro.get("router")},
            "documents": {k: (docs.get("metrics") or {}).get(k) for k in RET_METRICS} if docs.get("metrics") else None,
            "crag_retries": docs.get("crag_retries", docs.get("retries")), "median_ms": docs.get("median_ms"),
            "graph": {k: (r.get("graph_supersession") or {}).get(k) for k in ("ok", "n")} if r.get("graph_supersession") else None,
            "sql": r["sql"] if isinstance(r.get("sql"), dict) else
            ({"ok": sum(bool(x.get("ok")) for x in r["sql"]), "n": len(r["sql"])} if isinstance(r.get("sql"), list) else None),
            "follow_up": r["follow_up"] if isinstance(r.get("follow_up"), dict) else
            ({"ok": sum(bool(x.get("ok")) for x in r["follow_up"]), "n": len(r["follow_up"])}
             if isinstance(r.get("follow_up"), list) else None),
            "guardrails": r.get("guardrails") if isinstance(r.get("guardrails"), dict) and "counts" not in r.get("guardrails", {})
            else (r.get("guardrails") or {}).get("counts")}


def _routing_runs() -> list[dict]:
    out = []
    for p in eval_runs.list_kind("routing"):
        r = _load(p)
        if isinstance(r, dict) and r.get("routing"):
            out.append({"set": r.get("set"), "ts": r.get("ts"), "routing_only": r.get("routing_only"),
                        **_routing_from(r), "file": p.name, "source": "run"})
    saved = [(o["set"], o["ts"] or 0) for o in out]
    d = settings.data_dir
    for p in sorted(d.glob("eval_agent*.json")) if d.exists() else []:
        m = _LEGACY_AGENT.match(p.name)
        if not m:
            continue
        set_name = m.group(1) or "test128"
        ts = p.stat().st_mtime
        if any(s == set_name and abs(t - ts) < 900 for s, t in saved):
            continue
        r = _load(p)
        if not isinstance(r, dict) or not r.get("routing"):
            continue
        out.append({"set": set_name, "ts": ts, "routing_only": False, **_routing_from(r), "file": p.name,
                    "source": "older file"})
    return sorted(out, key=lambda o: o["ts"] or 0)


def _latest_by(runs: list[dict], key) -> list[dict]:
    best: dict = {}
    for r in runs:
        best[key(r)] = r   # runs are sorted oldest first, so the last one wins
    return sorted(best.values(), key=lambda r: str(key(r)))


def offline() -> dict:
    d = Path(settings.eval_runs_dir)
    answers = [a for a in (_answer_run(p) for p in (sorted(d.glob("answers-*.json")) if d.exists() else [])) if a]
    answers.sort(key=lambda a: a["ts"] or 0)
    ret, rout = _retrieval_runs(), _routing_runs()
    hist_a = [{k: a[k] for k in ("set", "judge", "mode", "ts", "file", "real_model", "hallucination_rate",
                                 "latency_ms_p50", "latency_ms_p95", "cost_per_question_usd")}
              | a["metrics"] | {"routing_accuracy": (a["routing"] or {}).get("accuracy")} for a in answers[-60:]]
    hist_r = [{"set": r["set"], "mode": r["mode"], "ts": r["ts"], "source": r["source"], **r["metrics"]} for r in ret[-60:]]
    hist_g = [{"set": r["set"], "ts": r["ts"], "source": r["source"], "accuracy": r["routing"]["accuracy"],
               "holdout_accuracy": _rate((r["routing"].get("holdout") or {}).get("ok") or 0,
                                         (r["routing"].get("holdout") or {}).get("n") or 0)}
              for r in rout[-60:]]
    sets = sorted({a["set"] for a in answers} | {r["set"] for r in ret} | {r["set"] for r in rout} - {None})
    return {"sets": sets,
            "answers": {"latest": _latest_by(answers, lambda a: (a["set"], a["judge"], a["mode"])), "history": hist_a},
            "retrieval": {"latest": _latest_by(ret, lambda r: (r["set"], r["mode"])), "history": hist_r},
            "routing": {"latest": _latest_by(rout, lambda r: r["set"]), "history": hist_g},
            "how_to_run": ["python scripts/eval_retrieval.py --set holdout120",
                           "python scripts/eval_agent.py --set holdout120",
                           "python scripts/eval_answers.py --set holdout120 --live"],
            "notes": ["Offline runs use the shared synthetic RBI test sets, so every bank sees the same offline numbers.",
                      "Hallucination rate = 1 - faithfulness (share of answer claims the sources don't support).",
                      "Runs whose answers came from the extractive fallback are marked: their generation numbers say "
                      "nothing about the LLM. A --live run's headline numbers cover the model's answers only."]}


# ------------------------------------------------------------------ live

WINDOWS = (1, 6, 24, 72, 168, 720)


def _bucket(ts: float, size: int) -> str:
    dt = datetime.fromtimestamp(ts - ts % size if size == 3600 else ts, opsdb._offset())
    return dt.strftime("%Y-%m-%d %H:00") if size == 3600 else dt.strftime("%Y-%m-%d")


def _axis(since: float, now: float, size: int) -> list[str]:
    out, t = [], since
    while t <= now + 1:
        b = _bucket(t, size)
        if not out or out[-1] != b:
            out.append(b)
        t += size
    b = _bucket(now, size)
    if out[-1] != b:
        out.append(b)
    return out


def _kind(by: str) -> str:
    if by == "cache":
        return "cache"
    if by in NO_LLM:
        return "fallback" if by != "none" else "none"
    return "model"


def _gen_block(items: list[dict]) -> dict:
    g = [s for s in items if s["grounded_share"] is not None]
    known = [s for s in items if s["knows"] is not None]
    return {"answers": len(items), "checked_by_guard": len(g),
            "hallucination_rate": _mean([1 - s["grounded_share"] for s in g]),
            "answers_with_unsupported_sentence": _rate(sum(s["grounded_share"] < 1 for s in g), len(g)),
            "no_answer_rate": _rate(sum(not s["knows"] for s in known), len(known))}


def live(tenant_id: str, hours: int = 24, user_id: str | None = None) -> dict:
    from .. import cache
    hours = int(hours)
    now = time.time()
    since = now - hours * 3600
    size = 3600 if hours <= 72 else 86400
    tr = traceindex.index().for_tenant(tenant_id, since, kinds=USER_KINDS)
    tr.sort(key=lambda s: s["start"] or 0)
    asked = [s for s in tr if s["status"] != "blocked"]
    for s in tr:
        s_by = answered_by(s) if s["status"] != "blocked" else "blocked"
        s["_by"] = s_by
    who = Counter(s["_by"] for s in asked)
    kinds = Counter(_kind(s["_by"]) for s in asked)
    fresh = [s for s in asked if not s["cache_hit"]]   # a cache hit reuses an earlier answer: not checked again

    # generation (output guard: share of sentences the sources don't support)
    gen = _gen_block(fresh)
    gen["by_writer"] = {k: _gen_block([s for s in fresh if _kind(s["_by"]) == k]) for k in ("model", "fallback")}
    gen["guard_actions"] = dict(Counter(s["guard_action"] for s in fresh if s["guard_action"]))
    samples = opsdb.samples_since(tenant_id, since)
    fb = opsdb.feedback_since(tenant_id, since)

    # retrieval
    agent = [s for s in fresh if s["kind"] == "agent"]
    retried = [s for s in agent if (s["attempts"] or 1) > 1 or s["rewrites"]]
    tops = [float(s["top_rerank"]) for s in agent if s["top_rerank"] is not None]

    # routing (no labels for live questions, so this is the distribution, not accuracy)
    routed = [s for s in asked if s["routes"]]
    combos = Counter("+".join(s["routes"]) for s in routed)
    tools = Counter(t for s in routed for t in s["routes"])
    sources = Counter(s["router_source"] or "?" for s in asked if s["kind"] == "agent" and s["router_source"])

    # cache (answer cache hit rate from traces; embedding cache from cache.embedding stages)
    seen = [s for s in asked if s["cache_hit"] is not None]
    emb_l = sum(s["embed_lookups"] for s in asked)
    emb_h = sum(s["embed_hits"] for s in asked)
    backends = Counter(s["cache_backend"] for s in asked if s["cache_backend"])
    try:
        cinfo = cache.info()
    except Exception as e:  # never fail the tab over the cache
        cinfo = {"error": f"{type(e).__name__}"[:80]}
    srv = cinfo.get("stats") or {}

    def _srv(kind):
        k = srv.get(kind) or {}
        return {**k, "hit_rate": _rate(k.get("hit", 0), k.get("hit", 0) + k.get("miss", 0))}

    # latency and cost
    lat = [latency(s) for s in asked]
    costs = opsdb.costs_since(tenant_id, since)
    cost_by_tid = {c["trace_id"]: c for c in costs}
    total_cost = round(sum(float(c["cost_usd"] or 0) for c in costs), 8)
    model_q = [s for s in asked if _kind(s["_by"]) == "model"]
    model_cost = sum(float((cost_by_tid.get(s["trace_id"]) or {}).get("cost_usd") or 0) for s in model_q)

    # per hour or day
    rows = {b: {"day": b, "questions": 0, "lat": [], "g": [], "known": 0, "dont_know": 0, "cache_seen": 0,
                "cache_hits": 0, "emb_l": 0, "emb_h": 0, "model": 0, "fallback": 0, "cost_usd": 0.0}
            for b in _axis(since, now, size)}
    for s in asked:
        b = rows.get(_bucket(s["start"] or now, size))
        if b is None:
            continue
        b["questions"] += 1
        b["lat"].append(latency(s))
        if not s["cache_hit"] and s["grounded_share"] is not None:
            b["g"].append(1 - s["grounded_share"])
        if s["knows"] is not None:
            b["known"] += 1; b["dont_know"] += not s["knows"]
        if s["cache_hit"] is not None:
            b["cache_seen"] += 1; b["cache_hits"] += bool(s["cache_hit"])
        b["emb_l"] += s["embed_lookups"]; b["emb_h"] += s["embed_hits"]
        k = _kind(s["_by"])
        if k in ("model", "fallback"):
            b[k] += 1
    for c in costs:
        b = rows.get(_bucket(c["ts"], size))
        if b is not None:
            b["cost_usd"] += float(c["cost_usd"] or 0)
    series = [{"day": b["day"], "questions": b["questions"], "p50_ms": pct(b["lat"], 50), "p95_ms": pct(b["lat"], 95),
               "hallucination_rate": _mean(b["g"]), "no_answer_rate": _rate(b["dont_know"], b["known"]),
               "cache_hit_rate": _rate(b["cache_hits"], b["cache_seen"]), "embed_hit_rate": _rate(b["emb_h"], b["emb_l"]),
               "model_answers": b["model"], "fallback_answers": b["fallback"], "cost_usd": round(b["cost_usd"], 8)}
              for b in rows.values()]

    # the latest questions (own only unless the role reads the whole bank's traces)
    recent = []
    for s in sorted(tr, key=lambda s: -(s["start"] or 0)):
        if user_id is not None and s["user_id"] != str(user_id):
            continue
        c = cost_by_tid.get(s["trace_id"]) or {}
        recent.append({"trace_id": s["trace_id"], "ts": s["start"], "question": s["question"], "status": s["status"],
                       "routes": s["routes"], "answered_by": s["_by"], "writer": _kind(s["_by"]) if s["_by"] != "blocked" else "blocked",
                       "latency_ms": latency(s), "grounded_share": s["grounded_share"], "unsupported": s["unsupported"],
                       "knows": s["knows"], "cache_hit": s["cache_hit"], "embed_hits": s["embed_hits"],
                       "embed_lookups": s["embed_lookups"], "attempts": s["attempts"], "guard": s["guard_action"],
                       "cost_usd": c.get("cost_usd"), "user_id": s["user_id"]})
        if len(recent) >= 25:
            break

    return {"tenant_id": str(tenant_id), "hours": hours, "since": since, "now": now,
            "bucket": "hour" if size == 3600 else "day", "recent_scope": "own" if user_id is not None else "tenant",
            "questions": {"asked": len(asked), "blocked": len(tr) - len(asked), "people": len({s["user_id"] for s in tr if s["user_id"]}),
                          "errors": sum(s["status"] == "error" for s in asked),
                          "error_rate": _rate(sum(s["status"] == "error" for s in asked), len(asked))},
            "answered_by": dict(who), "writers": dict(kinds),
            "generation": gen,
            "sampled": {**samples, "note": "live answers scored with the offline faithfulness scorer "
                                           "(ONLINE_EVAL_SAMPLE_RATE and every thumbs-down)"},
            "feedback": fb,
            "retrieval": {"crag_retry_rate": _rate(len(retried), len(agent)), "agent_questions": len(agent),
                          "avg_top_rerank": _mean(tops), "no_answer_rate": gen["no_answer_rate"]},
            "routing": {"questions": len(routed), "combos": dict(combos.most_common()), "tools": dict(tools),
                        "multi_tool_rate": _rate(sum(len(s["routes"]) > 1 for s in routed), len(routed)),
                        "router_source": dict(sources),
                        "note": "Live questions have no right answer to check against, so this is how questions were "
                                "routed, not routing accuracy. Accuracy is in the offline section."},
            "cache": {"answer_hit_rate": _rate(sum(bool(s["cache_hit"]) for s in seen), len(seen)),
                      "answer_lookups": len(seen), "answer_hits": sum(bool(s["cache_hit"]) for s in seen),
                      "embed_hit_rate": _rate(emb_h, emb_l), "embed_lookups": emb_l, "embed_hits": emb_h,
                      "backend_seen": dict(backends), "backend_now": cinfo.get("backend"), "configured": cinfo.get("configured"),
                      "enabled": cinfo.get("enabled"), "items": cinfo.get("items"),
                      "breaker": cinfo.get("breaker"),
                      "server_since_start": {"answer": _srv("answer"), "embedding": _srv("embedding")},
                      "note": "Hit rates for the window come from your bank's traces. 'Since start' counts are this "
                              "server's, all banks together (counts only), since the app last started."},
            "latency": {"p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95), "p99_ms": pct(lat, 99),
                        "p50_cache_hit_ms": pct([latency(s) for s in asked if s["cache_hit"]], 50),
                        "p50_fresh_ms": pct([latency(s) for s in fresh], 50)},
            "cost": {"total_usd": total_cost, "ledger_questions": len(costs),
                     "per_question_usd": round(total_cost / len(costs), 8) if costs else None,
                     "per_model_answer_usd": round(model_cost / len(model_q), 8) if model_q else None,
                     "tokens": sum(int(c["tokens_in"] or 0) + int(c["tokens_out"] or 0) for c in costs),
                     "unpriced_calls": sum(int(c["unpriced_calls"] or 0) for c in costs)},
            "series": series, "recent": recent}
