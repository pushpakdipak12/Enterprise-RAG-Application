"""Per-bank statistics for the dashboard tabs. Every function takes the tenant id of the verified
user and reads only that bank's rows: trace summaries (traceindex), the cost ledger, feedback and live
samples (observability.opsdb) and the audit log. Nothing here returns another bank's data.

    overview(t, days)     queries per day, p95 latency, error rate, cost, blocked and 429s
    quality(t, days)      latest saved eval runs (shared test sets), run history, feedback, live samples
    retrieval(t, days)    cache hit rate, CRAG retries, top cited documents, no-answer rate, refusal reasons
    models(t, days)       calls, tokens and cost per provider and model, fallbacks
    reliability(t, days)  breaker trips and rejections, dependency failures and timeouts, 429 and 503
    traces(t, ...)        the searchable trace list
"""
from __future__ import annotations
import json, math, os, threading, time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from ..config import settings
from ..observability import opsdb
from . import traceindex
from .traceindex import USER_KINDS, latency


def _since(days: int) -> float:
    return time.time() - max(1, int(days)) * 86400


def _day(ts) -> str | None:
    return opsdb.day_of(ts) if ts else None


def pct(values: list[float], p: float) -> float | None:
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    k = max(0, min(len(v) - 1, math.ceil(p / 100 * len(v)) - 1))   # nearest rank
    return round(v[k], 1)


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def _days_axis(days: int) -> list[str]:
    now = time.time()
    return [_day(now - i * 86400) for i in range(min(days, 90) - 1, -1, -1)]


# ------------------------------------------------------------------ audit (tenant-filtered, cached)

_ALOCK = threading.Lock()
_ACACHE: dict = {"key": None, "rows": []}


def _audit_rows() -> list[dict]:
    p = Path(settings.audit_log_path)
    try:
        st = p.stat()
    except FileNotFoundError:
        return []
    key = (str(p), st.st_size, st.st_mtime_ns)
    with _ALOCK:
        if _ACACHE["key"] != key:
            rows = []
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    try:
                        r["_ts"] = datetime.strptime(r.get("ts", ""), "%Y-%m-%dT%H:%M:%S%z").timestamp()
                    except ValueError:
                        r["_ts"] = 0.0
                    rows.append(r)
            _ACACHE.update(key=key, rows=rows)
        return _ACACHE["rows"]


def audit_for(tenant_id: str, since: float, actions: set[str] | None = None) -> list[dict]:
    t = str(tenant_id)
    return [r for r in _audit_rows() if str(r.get("tenant_id")) == t and r["_ts"] >= since
            and (actions is None or r.get("action") in actions)]


# ------------------------------------------------------------------ tabs

def _user_traces(tenant_id: str, days: int) -> list[dict]:
    return traceindex.index().for_tenant(tenant_id, _since(days), kinds=USER_KINDS)


def overview(tenant_id: str, days: int = 14) -> dict:
    tr = _user_traces(tenant_id, days)
    by = defaultdict(lambda: {"queries": 0, "errors": 0, "blocked": 0, "degraded": 0, "lat": []})
    for s in tr:
        d = by[_day(s["start"])]
        d["queries"] += 1
        d["errors"] += s["status"] == "error"
        d["blocked"] += s["status"] == "blocked"
        d["degraded"] += s["status"] == "degraded"
        d["lat"].append(latency(s))
    cost = opsdb.cost_summary(tenant_id, days, "day")
    cost_by_day = {g["day"]: g for g in cost["groups"]}
    limited = Counter(_day(r["_ts"]) for r in audit_for(tenant_id, _since(days), {"rate_limited"}))
    rows = []
    for day in _days_axis(days):
        d, c = by.get(day), cost_by_day.get(day) or {}
        n = d["queries"] if d else 0
        rows.append({"day": day, "queries": n, "errors": d["errors"] if d else 0,
                     "error_rate": _rate(d["errors"], n) if d else None,
                     "p50_ms": pct(d["lat"], 50) if d else None, "p95_ms": pct(d["lat"], 95) if d else None,
                     "blocked": d["blocked"] if d else 0, "degraded": d["degraded"] if d else 0,
                     "rate_limited": limited.get(day, 0),
                     "cost_usd": c.get("cost_usd") or 0, "llm_calls": c.get("llm_calls") or 0})
    lat = [latency(s) for s in tr]
    total = cost["total"]
    users = {s["user_id"] for s in tr if s["user_id"]}
    return {"tenant_id": str(tenant_id), "days": days,
            "kpis": {"queries": len(tr), "users": len(users), "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95),
                     "error_rate": _rate(sum(s["status"] == "error" for s in tr), len(tr)),
                     "blocked": sum(s["status"] == "blocked" for s in tr),
                     "degraded_rate": _rate(sum(s["status"] == "degraded" for s in tr), len(tr)),
                     "rate_limited": sum(limited.values()),
                     "cost_usd": total.get("cost_usd") or 0, "ledger_queries": total.get("queries") or 0,
                     "cost_per_query_usd": total.get("cost_per_query_usd"),
                     "by_endpoint": dict(Counter(s["kind"] for s in tr))},
            "by_day": rows,
            "notes": ["Queries, latency and errors come from the traces of your bank's /api/ask and /api/chat "
                      "requests; cost comes from the cost ledger (only answers recorded while COST_TRACKING was on)."]}


def _latest_runs() -> list[dict]:
    d = Path(settings.eval_runs_dir)
    out = []
    for p in sorted(d.glob("latest-*.json")) if d.exists() else []:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        cmp = r.get("comparison") or {}
        out.append({"set": r.get("set"), "judge": r.get("judge"), "judge_note": r.get("judge_note"),
                    "endpoint": r.get("endpoint"), "ts": r.get("ts"), "summary": r.get("summary"),
                    "by_category": r.get("by_category"), "generators": r.get("generators"),
                    "gate": {"ok": cmp.get("ok"), "failures": cmp.get("failures"), "baseline": cmp.get("baseline")}
                    if cmp else None, "file": p.name})
    return out


def _run_history(limit: int = 40) -> list[dict]:
    d = Path(settings.eval_runs_dir)
    files = sorted(d.glob("answers-*.json")) if d.exists() else []
    out = []
    for p in files[-limit:]:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        s = r.get("summary") or {}
        out.append({"set": r.get("set"), "judge": r.get("judge"), "ts": r.get("ts"), "file": p.name,
                    **{k: s.get(k) for k in ("faithfulness", "answer_relevance", "context_precision",
                                             "context_recall", "answer_correctness", "refusal_accuracy",
                                             "false_refusal_rate")}})
    return out


def quality(tenant_id: str, days: int = 30) -> dict:
    fb = opsdb.feedback_list(tenant_id, 200, days)
    return {"tenant_id": str(tenant_id), "days": days,
            "eval": {"latest": _latest_runs(), "history": _run_history(),
                     "note": "Eval runs use the shared RBI test sets (no bank data), so every bank sees the same scores. "
                             "Runs with judge 'offline' were scored without an LLM."},
            "feedback": fb, "live": opsdb.sample_summary(tenant_id, days),
            "samples": opsdb.samples(tenant_id, 50)}


def retrieval(tenant_id: str, days: int = 14, registry: dict | None = None) -> dict:
    tr = _user_traces(tenant_id, days)
    answered = [s for s in tr if s["status"] != "blocked"]
    cache_seen = [s for s in answered if s["cache_hit"] is not None]
    hits = sum(bool(s["cache_hit"]) for s in cache_seen)
    agent = [s for s in answered if s["kind"] == "agent" and not s["cache_hit"]]
    retried = [s for s in agent if (s["attempts"] or 1) > 1 or s["rewrites"]]
    knows_seen = [s for s in answered if s["knows"] is not None]
    no_answer = sum(not s["knows"] for s in knows_seen)
    q = audit_for(tenant_id, _since(days), {"query", "agent_query"})
    cited, reasons = Counter(), Counter()
    for r in q:
        for d in set(r.get("cited_doc_ids") or []):
            cited[d] += 1
        if r.get("refused") or r.get("knows") is False:
            reasons[r.get("reason") or "no supporting passage"] += 1
    reg = registry or {}
    top = []
    for doc_id, n in cited.most_common(15):
        m = reg.get(doc_id) or {}
        if m and str(m.get("tenant_id")) not in (settings.shared_tenant_id, str(tenant_id)):
            continue   # never name another bank's document (cannot happen: audit rows are this bank's)
        top.append({"doc_id": doc_id, "citations": n, "ref_no": m.get("ref_no"), "title": m.get("title"),
                    "status": m.get("status"), "private": str(m.get("tenant_id")) == str(tenant_id)})
    by = defaultdict(lambda: {"queries": 0, "cache_hits": 0, "cache_seen": 0, "retried": 0, "agent": 0,
                              "no_answer": 0, "knows_seen": 0})
    for s in answered:
        d = by[_day(s["start"])]
        d["queries"] += 1
        if s["cache_hit"] is not None:
            d["cache_seen"] += 1; d["cache_hits"] += bool(s["cache_hit"])
        if s["kind"] == "agent" and not s["cache_hit"]:
            d["agent"] += 1; d["retried"] += ((s["attempts"] or 1) > 1 or bool(s["rewrites"]))
        if s["knows"] is not None:
            d["knows_seen"] += 1; d["no_answer"] += not s["knows"]
    rows = [{"day": day, "queries": by[day]["queries"] if day in by else 0,
             "cache_hit_rate": _rate(by[day]["cache_hits"], by[day]["cache_seen"]) if day in by else None,
             "crag_retry_rate": _rate(by[day]["retried"], by[day]["agent"]) if day in by else None,
             "no_answer_rate": _rate(by[day]["no_answer"], by[day]["knows_seen"]) if day in by else None}
            for day in _days_axis(days)]
    return {"tenant_id": str(tenant_id), "days": days,
            "kpis": {"cache_hit_rate": _rate(hits, len(cache_seen)), "cache_lookups": len(cache_seen),
                     "crag_retry_rate": _rate(len(retried), len(agent)), "agent_questions": len(agent),
                     "extra_attempts": sum(max(0, (s["attempts"] or 1) - 1) for s in agent),
                     "no_answer_rate": _rate(no_answer, len(knows_seen)), "answers": len(knows_seen)},
            "by_day": rows, "top_documents": top, "refusal_reasons": dict(reasons.most_common(10))}


def models(tenant_id: str, days: int = 14) -> dict:
    tr = _user_traces(tenant_id, days)
    agg: dict = {}
    fb = Counter()
    for s in tr:
        for m in s["llm"].values():
            a = agg.setdefault((m["provider"], m["model"]), {"provider": m["provider"], "model": m["model"],
                                                             "calls": 0, "errors": 0, "tokens_in": 0,
                                                             "tokens_out": 0, "latency_ms": 0.0})
            for k in ("calls", "errors", "tokens_in", "tokens_out", "latency_ms"):
                a[k] += m[k]
        for f in s["fallbacks"]:
            fb[(f.get("from") or "?", f.get("to") or "?")] += 1
    cost = {(g["provider"], g["model"]): g for g in opsdb.cost_summary(tenant_id, days, "model")["groups"]}
    rows = []
    for (p, mdl), a in sorted(agg.items(), key=lambda kv: -kv[1]["calls"]):
        c = [g for (gp, gm), g in cost.items() if gp == p and gm == mdl]
        rows.append({**a, "avg_latency_ms": round(a["latency_ms"] / a["calls"], 1) if a["calls"] else None,
                     "cost_usd": round(sum(g.get("cost_usd") or 0 for g in c), 8),
                     "priced": all(g.get("priced", 1) for g in c) if c else None})
    for (p, mdl), g in cost.items():   # models in the ledger whose traces have rolled out of the index
        if (p, mdl) not in agg:
            rows.append({"provider": p, "model": mdl, "calls": g.get("llm_calls") or 0, "errors": None,
                         "tokens_in": g.get("tokens_in") or 0, "tokens_out": g.get("tokens_out") or 0,
                         "avg_latency_ms": None, "cost_usd": g.get("cost_usd") or 0, "priced": bool(g.get("priced"))})
    by_purpose = [g for g in opsdb.cost_summary(tenant_id, days, "model")["groups"]]
    answered = [s for s in tr if s["status"] != "blocked"]
    with_fb = sum(bool(s["fallbacks"]) for s in answered)
    return {"tenant_id": str(tenant_id), "days": days, "models": rows, "by_purpose": by_purpose,
            "fallbacks": [{"from": a, "to": b, "count": n} for (a, b), n in fb.most_common()],
            "kpis": {"llm_calls": sum(r["calls"] or 0 for r in rows),
                     "tokens": sum((r["tokens_in"] or 0) + (r["tokens_out"] or 0) for r in rows),
                     "cost_usd": round(sum(r["cost_usd"] or 0 for r in rows), 8),
                     "fallbacks": sum(fb.values()), "answers_with_fallback_rate": _rate(with_fb, len(answered))}}


def reliability(tenant_id: str, days: int = 14) -> dict:
    tr = [s for s in traceindex.index().for_tenant(tenant_id, _since(days))]
    trips, rejects, fails, timeouts = Counter(), Counter(), Counter(), 0
    for s in tr:
        for t in s["breaker_trips"]:
            if t.get("to") == "open":
                trips[t["dependency"]] += 1
        for d, n in s["breaker_rejects"].items():
            rejects[d] += n
        for d, n in s["dep_failures"].items():
            fails[d] += n
        timeouts += s["timeouts"]
    au = audit_for(tenant_id, _since(days), {"rate_limited", "dependency_unavailable", "request_too_large"})
    limited = Counter(r.get("scope_name") or "?" for r in au if r["action"] == "rate_limited")
    unavailable = Counter(r.get("dependency") or "?" for r in au if r["action"] == "dependency_unavailable")
    deps = sorted(set(trips) | set(rejects) | set(fails) | set(unavailable))
    from .. import resilience
    by = defaultdict(lambda: {"failures": 0, "timeouts": 0, "trips": 0, "rate_limited": 0, "unavailable": 0})
    for s in tr:
        d = by[_day(s["start"])]
        d["failures"] += sum(s["dep_failures"].values()); d["timeouts"] += s["timeouts"]
        d["trips"] += sum(t.get("to") == "open" for t in s["breaker_trips"])
    for r in au:
        d = by[_day(r["_ts"])]
        if r["action"] == "rate_limited":
            d["rate_limited"] += 1
        elif r["action"] == "dependency_unavailable":
            d["unavailable"] += 1
    return {"tenant_id": str(tenant_id), "days": days,
            "kpis": {"breaker_trips": sum(trips.values()), "breaker_rejections": sum(rejects.values()),
                     "dependency_failures": sum(fails.values()), "timeouts": timeouts,
                     "rate_limited": sum(limited.values()), "unavailable_503": sum(unavailable.values()),
                     "too_large_413": sum(r["action"] == "request_too_large" for r in au)},
            "dependencies": [{"dependency": d, "breaker_trips": trips.get(d, 0), "rejections": rejects.get(d, 0),
                              "failures": fails.get(d, 0), "unavailable_503": unavailable.get(d, 0)} for d in deps],
            "rate_limited_by_scope": dict(limited),
            "by_day": [{"day": day, **(by[day] if day in by else
                                       {"failures": 0, "timeouts": 0, "trips": 0, "rate_limited": 0, "unavailable": 0})}
                       for day in _days_axis(days)],
            # the breakers are shared by the whole server (state only: no tenant data)
            "breakers_now": resilience.states()}


STATUSES = ("ok", "degraded", "error", "blocked")


def traces(tenant_id: str, user_id: str | None = None, q: str = "", status: str = "", kind: str = "",
           min_ms: float | None = None, days: int = 30, limit: int = 100, before: float | None = None) -> dict:
    """The trace list of one bank (user_id set: only that user's). Newest first."""
    rows = traceindex.index().for_tenant(tenant_id, _since(days))
    ql = (q or "").strip().lower()
    out = []
    for s in sorted(rows, key=lambda s: -(s["start"] or 0)):
        if user_id is not None and s["user_id"] != str(user_id):
            continue
        if kind and s["kind"] != kind:
            continue
        if not kind and s["kind"] not in (*USER_KINDS, "gateway"):
            continue
        if status and s["status"] != status:
            continue
        lat = latency(s)
        if min_ms is not None and (lat or 0) < min_ms:
            continue
        if before is not None and (s["start"] or 0) >= before:
            continue
        if ql and not any(ql in str(x).lower() for x in (s["trace_id"], s["request_id"], s["question"],
                                                           s["user_id"], s["role"], " ".join(s["error_stages"]),
                                                           (s["first_error"] or {}).get("error"))):
            continue
        out.append({k: s[k] for k in ("trace_id", "request_id", "kind", "start", "user_id", "role", "question",
                                       "status", "spans", "errors", "first_error", "error_stages", "knows",
                                       "cache_hit", "attempts", "http_status", "block_reason", "conversation_id")}
                   | {"latency_ms": lat, "models": sorted({m["provider"] for m in s["llm"].values()}),
                      "fallbacks": len(s["fallbacks"])})
        if len(out) >= limit:
            break
    counts = Counter(s["status"] for s in rows if (user_id is None or s["user_id"] == str(user_id))
                     and s["kind"] in (*USER_KINDS, "gateway"))
    return {"tenant_id": str(tenant_id), "scope": "own" if user_id is not None else "tenant",
            "counts": {k: counts.get(k, 0) for k in STATUSES}, "traces": out,
            "next_before": out[-1]["start"] if len(out) >= limit else None}


def trace_tree(records: list[dict]) -> list[dict]:
    """Spans of one trace nested by parent id (children in start order)."""
    spans = [r for r in records if r.get("type") == "span"]
    ids = {s["span_id"] for s in spans if s.get("span_id")}
    kids = defaultdict(list)
    for s in spans:
        kids[s.get("parent_id") if s.get("parent_id") in ids else None].append(s)

    def build(pid, depth=0):
        out = []
        for s in sorted(kids.get(pid, []), key=lambda r: r.get("start") or 0):
            out.append({**{k: s.get(k) for k in ("span_id", "parent_id", "stage", "status", "latency_ms", "attempt",
                                                  "input", "output", "error", "meta", "start", "tenant_id", "role")},
                        "depth": depth, "children": build(s.get("span_id"), depth + 1) if depth < 30 else []})
        return out
    return build(None)


def env_info() -> dict:
    return {"trace_file": os.path.basename(traceindex.trace_file()), "indexed_traces": traceindex.index().size(),
            "max_traces": settings.dashboard_max_traces}
