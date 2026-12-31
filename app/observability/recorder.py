"""One call per answer: record_answer(result, principal, endpoint, contexts).

Called at the end of rag.answer() (/api/ask) and supervisor.run() (/api/chat). It
- counts the query (outcome, generator, routes, retries, citations, top retrieval score) in /metrics,
- adds up the LLM calls of the answer's trace (each `llm.<provider>` span reports its model, purpose
  and tokens; metrics.on_span hands them here) and prices them with the price table,
- writes one cost ledger row (and one row per model and purpose) to the ops database,
- samples the answer for online quality (ONLINE_EVAL_SAMPLE_RATE): scores its faithfulness with the
  offline scorer against the passages and facts the answer was given, and stores the sample,
- keeps the last answers in memory for a while, so a thumbs-down can add its answer to the samples.
Nothing here can fail an answer: every step is wrapped and counted in rag_observability_errors_total.
"""
from __future__ import annotations
import random, threading, time
from collections import OrderedDict

from ..config import settings
from . import costs, metrics

_LOCK = threading.Lock()
_ACC: "OrderedDict[str, list]" = OrderedDict()      # trace id -> LLM calls so far
_RECENT: "OrderedDict[str, dict]" = OrderedDict()   # trace id -> sample payload (for thumbs-down)
MAX_ACC, MAX_RECENT, RECENT_TTL_S = 20000, 2000, 6 * 3600
_rand = random.random  # tests replace it


def add_llm_call(trace_id: str | None, provider: str, meta: dict):
    if not trace_id:
        return
    tin, tout = int(meta.get("tokens_in") or 0), int(meta.get("tokens_out") or 0)
    c = costs.cost(provider, meta.get("model") or "", tin, tout)
    call = {"provider": provider, "model": meta.get("model") or "", "purpose": meta.get("purpose") or "",
            "tokens_in": tin, "tokens_out": tout, "cost_usd": c.usd, "priced": c.priced,
            "estimated": bool(meta.get("tokens_estimated"))}
    with _LOCK:
        _ACC.setdefault(trace_id, []).append(call)
        _ACC.move_to_end(trace_id)
        while len(_ACC) > MAX_ACC:
            _ACC.popitem(last=False)


def take_calls(trace_id: str) -> list[dict]:
    with _LOCK:
        return _ACC.pop(trace_id, [])


def summarize(calls: list[dict]) -> dict:
    """Totals of a list of LLM calls, and the same per (provider, model, purpose)."""
    by: dict = {}
    for c in calls:
        k = (c["provider"], c["model"], c["purpose"])
        m = by.setdefault(k, {"provider": k[0], "model": k[1], "purpose": k[2], "calls": 0, "tokens_in": 0,
                              "tokens_out": 0, "cost_usd": 0.0, "priced": True})
        m["calls"] += 1; m["tokens_in"] += c["tokens_in"]; m["tokens_out"] += c["tokens_out"]
        m["cost_usd"] = round(m["cost_usd"] + c["cost_usd"], 10); m["priced"] = m["priced"] and c["priced"]
    return {"llm_calls": len(calls), "tokens_in": sum(c["tokens_in"] for c in calls),
            "tokens_out": sum(c["tokens_out"] for c in calls),
            "cost_usd": round(sum(c["cost_usd"] for c in calls), 10),
            "unpriced_calls": sum(not c["priced"] for c in calls),
            "tokens_estimated": int(any(c["estimated"] for c in calls)), "models": list(by.values())}


def _outcome(result: dict) -> str:
    if result.get("blocked"):
        return "blocked"
    return "answered" if result.get("knows") else "dont_know"


def _generator(result: dict) -> str:
    g = (result.get("generator") or {}).get("backend")
    if not g:
        g = ((result.get("models") or {}).get("synthesis") or {}).get("provider") or \
            ((result.get("models") or {}).get("documents") or {}).get("provider")
    return metrics.clean(g or "none")


def record_answer(result: dict, principal, endpoint: str, contexts: list[str] | None = None) -> dict | None:
    """See the module docstring. Returns the cost summary (also put on the result as `cost`)."""
    try:
        return _record(result, principal, endpoint, contexts)
    except Exception:
        metrics.OBS_ERRORS.labels("record").inc()
        return None


def _record(result: dict, pr, endpoint: str, contexts: list[str] | None) -> dict:
    tid = result.get("trace_id")
    tenant = metrics.tenant_label(getattr(pr, "tenant_id", None))
    cache_hit = bool((result.get("cache") or {}).get("hit"))
    calls = take_calls(tid) if tid else []
    summ = summarize(calls)

    if settings.metrics:
        metrics.QUERIES.labels(endpoint, tenant, _outcome(result)).inc()
        metrics.QUERY_LAT.labels(endpoint, "hit" if cache_hit else "miss").observe((result.get("latency_ms") or 0) / 1000)
        if not result.get("blocked"):
            if not cache_hit:
                metrics.GEN.labels(endpoint, _generator(result)).inc()
                metrics.QUERY_COST.labels(endpoint).observe(summ["cost_usd"])
            if result.get("degraded"):
                metrics.DEGRADED.labels(endpoint, tenant).inc()
            for r in (result.get("plan") or {}).get("routes") or []:
                metrics.ROUTES.labels(metrics.clean(r)).inc()
            attempts = (result.get("crag") or {}).get("attempts") or []
            if len(attempts) > 1:
                metrics.CRAG_RETRIES.inc(len(attempts) - 1)
            chosen = next((a for a in attempts if a.get("n") == (result.get("crag") or {}).get("chosen")), None)
            if chosen:
                metrics.CRAG_VERDICT.labels(metrics.clean(chosen.get("verdict"))).inc()
            ret = result.get("retrieved") or []
            if ret and not cache_hit:
                metrics.TOP_SCORE.labels(endpoint).observe(float(ret[0].get("score") or 0))
            rr = result.get("retrieval") or {}
            if rr.get("refused") and not cache_hit:
                metrics.RETR_REFUSED.labels(metrics.clean(rr.get("reason"))).inc()
            metrics.CITATIONS.labels(endpoint).observe(len(result.get("citations") or []))

    cost = {k: v for k, v in summ.items() if k != "models"}
    cost["currency"] = "USD"
    result["cost"] = {**cost, "models": summ["models"]}
    if settings.cost_tracking and tid:
        from . import opsdb
        opsdb.record_cost({"trace_id": tid, "tenant_id": getattr(pr, "tenant_id", None),
                           "user_id": getattr(pr, "user_id", None), "role": getattr(pr, "role", None),
                           "endpoint": endpoint, "cache_hit": int(cache_hit), "degraded": int(bool(result.get("degraded"))),
                           "knows": int(bool(result.get("knows"))), "blocked": int(bool(result.get("blocked"))),
                           "latency_ms": result.get("latency_ms"), **cost}, summ["models"])

    # online quality: keep recent real answers; score a sample
    if tid and not result.get("blocked") and not getattr(pr, "system", False) and contexts is not None:
        payload = {"trace_id": tid, "tenant_id": getattr(pr, "tenant_id", None), "endpoint": endpoint,
                   "question": result.get("resolved_question") or result.get("question"),
                   "answer": result.get("answer") or "", "knows": bool(result.get("knows")),
                   "contexts": [c[:4000] for c in contexts[:12]], "t": time.time()}
        with _LOCK:
            _RECENT[tid] = payload
            while len(_RECENT) > MAX_RECENT:
                _RECENT.popitem(last=False)
        if not cache_hit and result.get("knows") and _rand() < settings.online_eval_sample_rate:
            sample(payload, reason="random")
    return result["cost"]


def sample(payload: dict, reason: str, feedback: str | None = None) -> dict | None:
    """Score one live answer with the offline faithfulness scorer and store it."""
    from ..quality import scorer
    from ..safety import pii
    from . import opsdb
    f = scorer.faithfulness(payload["answer"], payload["contexts"], payload["knows"])
    row = {"trace_id": payload["trace_id"], "tenant_id": payload["tenant_id"], "endpoint": payload["endpoint"],
           "reason": reason, "question": pii.mask(payload["question"] or ""), "answer": pii.mask(payload["answer"]),
           "contexts": [pii.mask(c) for c in payload["contexts"]], "knows": int(payload["knows"]),
           "faithfulness": f["score"], "claims": f["claims"], "unsupported": f["unsupported"],
           "scorer": "offline", "feedback": feedback}
    opsdb.put_sample(row)
    t = metrics.tenant_label(payload["tenant_id"])
    metrics.ONLINE_SAMPLES.labels(t, reason).inc()
    if f["score"] is not None:
        metrics.ONLINE_FAITH.labels(t, payload["endpoint"]).observe(f["score"])
    return row


def on_feedback(trace_id: str, tenant_id: str, rating: str):
    metrics.FEEDBACK.labels(metrics.tenant_label(tenant_id), rating).inc()
    if rating == "down" and settings.online_sample_downvotes:
        with _LOCK:
            p = _RECENT.get(trace_id)
        if p and time.time() - p["t"] < RECENT_TTL_S and str(p["tenant_id"]) == str(tenant_id):
            try:
                sample(p, reason="thumbs_down", feedback="down")
            except Exception:
                metrics.OBS_ERRORS.labels("sample").inc()


def reset():
    """Tests."""
    with _LOCK:
        _ACC.clear(); _RECENT.clear()
