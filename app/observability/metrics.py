"""Prometheus metrics: GET /metrics (text format), scraped by Prometheus (monitoring/prometheus).

Where the numbers come from
- HTTP: MetricsMiddleware (outermost ASGI layer, so gateway refusals 401/413/429 count too) records
  every request by route template (e.g. /api/chat/{conversation_id}), method and status.
- Stages: every finished traced span goes to on_span() (tracing.add_observer). That gives stage
  latency and errors, guardrail blocks, cache lookups, LLM calls, tokens and cost, fallbacks,
  breaker changes, dependency failures and rate-limit refusals, from the same events the traces show.
- Answers: recorder.record_answer() counts queries, outcomes, routes, retries and cost per query.
- At scrape time: breaker states (resilience.states()), cache counters (cache.stats()), today's
  cost per bank (the ledger) and the latest saved answer-eval scores (EVAL_RUNS_DIR).

Labels are kept few and bounded: route templates (not raw paths), stage names from the code,
provider/model/purpose, reason codes, and the bank's code (TRNG, VDKS, ... ; "shared" for the
system principal; METRICS_TENANT_LABELS=false puts "all"). Never a user id, a question, a trace id
or a raw error message.

One process = one set of counters. With several uvicorn workers each worker has its own; run one
worker, or (phase 7) use prometheus_client's multiprocess mode.
"""
from __future__ import annotations
import json, re, threading, time
from pathlib import Path

from prometheus_client import (CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram,
                               ProcessCollector, PlatformCollector, generate_latest)
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

try:  # no *_created series: they double the output and dashboards don't use them
    from prometheus_client import disable_created_metrics
    disable_created_metrics()
except ImportError:
    pass

from ..config import settings
from . import costs

REGISTRY = CollectorRegistry(auto_describe=True)
try:
    ProcessCollector(registry=REGISTRY)
    PlatformCollector(registry=REGISTRY)
except Exception:  # not available on every platform
    pass

LAT = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40)
STAGE_LAT = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)
COST_B = (0, 0.00001, 0.00005, 0.0001, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1)
SCORE_B = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0)

BUILD = Gauge("rag_build_info", "App version", ["version", "phase"], registry=REGISTRY)
BUILD.labels("0.6.0", "6").set(1)
HTTP_REQ = Counter("rag_http_requests_total", "HTTP requests", ["route", "method", "status"], registry=REGISTRY)
HTTP_LAT = Histogram("rag_http_request_duration_seconds", "HTTP request latency", ["route", "method"],
                     buckets=LAT, registry=REGISTRY)
HTTP_INFLIGHT = Gauge("rag_http_requests_in_progress", "HTTP requests being served", ["route"], registry=REGISTRY)
STAGE_LAT_H = Histogram("rag_stage_duration_seconds", "Latency of each traced pipeline stage", ["stage", "status"],
                        buckets=STAGE_LAT, registry=REGISTRY)
STAGE_ERR = Counter("rag_stage_errors_total", "Traced stages that ended in an error", ["stage"], registry=REGISTRY)
QUERIES = Counter("rag_queries_total", "Questions answered, by outcome (answered, dont_know, blocked)",
                  ["endpoint", "tenant", "outcome"], registry=REGISTRY)
QUERY_LAT = Histogram("rag_query_duration_seconds", "End-to-end answer latency (inside the endpoint)",
                      ["endpoint", "cache"], buckets=LAT, registry=REGISTRY)
GEN = Counter("rag_answers_by_generator_total", "Which generator wrote the answer (groq, gemini, extractive, none)",
              ["endpoint", "generator"], registry=REGISTRY)
DEGRADED = Counter("rag_answers_degraded_total", "Answers that needed a fallback (never cached)", ["endpoint", "tenant"],
                   registry=REGISTRY)
ROUTES = Counter("rag_agent_routes_total", "Tools the agent planned, per question", ["tool"], registry=REGISTRY)
CRAG_RETRIES = Counter("rag_crag_retries_total", "Extra retrieval attempts made by the corrective loop", registry=REGISTRY)
CRAG_VERDICT = Counter("rag_crag_verdicts_total", "Verdict of the chosen retrieval attempt", ["verdict"], registry=REGISTRY)
TOP_SCORE = Histogram("rag_retrieval_top_score", "Score of the best retrieved chunk", ["endpoint"],
                      buckets=(0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 2, 5, 10), registry=REGISTRY)
RETR_REFUSED = Counter("rag_retrieval_refusals_total", "Retrieval refused (no access, unknown reference, low score)",
                       ["reason"], registry=REGISTRY)
CITATIONS = Histogram("rag_answer_citations", "Citations per answer", ["endpoint"], buckets=(0, 1, 2, 3, 4, 6, 8, 12),
                      registry=REGISTRY)
GUARD_BLOCK = Counter("rag_guardrail_blocks_total", "Questions or answers blocked by a guardrail", ["stage", "reason", "tenant"],
                      registry=REGISTRY)
GUARD_REWRITE = Counter("rag_guardrail_rewrites_total", "Answers the output guard rewrote or flagged", ["action", "tenant"],
                        registry=REGISTRY)
CTX_DROPPED = Counter("rag_context_chunks_dropped_total", "Retrieved chunks dropped by the context guard", ["tenant"],
                      registry=REGISTRY)
PII = Counter("rag_pii_masked_total", "Requests where PII was masked", ["where"], registry=REGISTRY)
ANSWER_CACHE = Counter("rag_answer_cache_lookups_total", "Answer cache lookups", ["tenant", "result"], registry=REGISTRY)
CACHE_FALLBACK = Counter("rag_cache_fallbacks_total", "Cache calls that fell back from Redis to memory", ["op"],
                         registry=REGISTRY)
LLM_CALLS = Counter("rag_llm_calls_total", "LLM provider calls", ["provider", "model", "purpose", "status"], registry=REGISTRY)
LLM_LAT = Histogram("rag_llm_call_duration_seconds", "LLM call latency (with retries)", ["provider", "model"],
                    buckets=LAT, registry=REGISTRY)
LLM_FALLBACK = Counter("rag_llm_fallbacks_total", "Switches to the next model provider", ["from_provider", "to_provider"],
                       registry=REGISTRY)
TOKENS = Counter("rag_llm_tokens_total", "LLM tokens", ["provider", "model", "direction", "tenant"], registry=REGISTRY)
TOKENS_EST = Counter("rag_llm_tokens_estimated_total", "Tokens estimated because the provider sent no counts",
                     ["provider", "direction"], registry=REGISTRY)
COST = Counter("rag_llm_cost_usd_total", "LLM cost in USD from the price table", ["provider", "model", "tenant"],
               registry=REGISTRY)
UNPRICED = Counter("rag_llm_unpriced_calls_total", "LLM calls to a model missing from the price table",
                   ["provider", "model"], registry=REGISTRY)
QUERY_COST = Histogram("rag_query_cost_usd", "LLM cost of one answered question (USD)", ["endpoint"], buckets=COST_B,
                       registry=REGISTRY)
BREAKER_CHANGE = Counter("rag_breaker_transitions_total", "Circuit breaker state changes", ["dependency", "to"],
                         registry=REGISTRY)
BREAKER_REJECT = Counter("rag_breaker_rejections_total", "Calls refused because the breaker was open", ["dependency"],
                         registry=REGISTRY)
DEP_FAIL = Counter("rag_dependency_failures_total", "Failed calls to an outside dependency (each try)", ["dependency"],
                   registry=REGISTRY)
GATEWAY = Counter("rag_gateway_refusals_total", "Requests the gateway refused", ["decision"], registry=REGISTRY)
RATE_LIMITED = Counter("rag_rate_limited_total", "Requests refused with 429", ["scope", "tenant"], registry=REGISTRY)
FEEDBACK = Counter("rag_feedback_total", "Thumbs up and down on answers", ["tenant", "rating"], registry=REGISTRY)
ONLINE_FAITH = Histogram("rag_online_faithfulness", "Offline faithfulness score of sampled live answers", ["tenant", "endpoint"],
                         buckets=SCORE_B, registry=REGISTRY)
ONLINE_SAMPLES = Counter("rag_online_samples_total", "Live answers sampled for quality scoring", ["tenant", "reason"],
                         registry=REGISTRY)
OBS_ERRORS = Counter("rag_observability_errors_total", "Failures inside metrics or cost recording (answers not affected)",
                     ["where"], registry=REGISTRY)

_NAME = re.compile(r"^[a-z0-9_.]{1,60}$")
_CODE = re.compile(r"^[a-z0-9_]{1,40}$")
_TENANTS: dict = {"loaded": 0.0, "map": {}}


def clean(v, allowed=_CODE, other="other") -> str:
    s = str(v if v is not None else "none").strip().lower()
    return s if allowed.match(s) else other


def tenant_label(tenant_id) -> str:
    """The bank's short code for a tenant id: a fixed, small set of values."""
    if not settings.metrics_tenant_labels:
        return "all"
    if tenant_id is None or tenant_id == "":
        return "none"
    t = str(tenant_id)
    if t == settings.shared_tenant_id:
        return "shared"
    if time.time() - _TENANTS["loaded"] > 300:
        try:
            from ..security.directory import directory
            _TENANTS["map"] = {str(k): str(v.get("code") or k).upper() for k, v in directory().tenants.items()}
        except Exception:
            pass
        _TENANTS["loaded"] = time.time()
    return _TENANTS["map"].get(t, "other")


def model_label(m) -> str:
    s = str(m or "none")
    return s if re.match(r"^[A-Za-z0-9_.:/-]{1,80}$", s) else "other"


# ------------------------------------------------------------------ span observer

def on_span(rec: dict):
    """Called with every finished span (tracing observer)."""
    try:
        _on_span(rec)
    except Exception:
        OBS_ERRORS.labels("span").inc()


def _on_span(rec: dict):
    st = rec.get("stage") or ""
    status = clean(rec.get("status"))
    meta = rec.get("meta") or {}
    lat = (rec.get("latency_ms") or 0) / 1000
    name = st if _NAME.match(st) else "other"
    STAGE_LAT_H.labels(name, status).observe(lat)
    if status == "error":
        STAGE_ERR.labels(name).inc()
    tenant = tenant_label(rec.get("tenant_id"))

    if st.startswith("llm.") and st != "llm.fallback":
        provider, model = clean(st[4:]), model_label(meta.get("model"))
        LLM_CALLS.labels(provider, model, clean(meta.get("purpose")), status).inc()
        LLM_LAT.labels(provider, model).observe(lat)
        if status == "ok":
            tin, tout = int(meta.get("tokens_in") or 0), int(meta.get("tokens_out") or 0)
            TOKENS.labels(provider, model, "in", tenant).inc(tin)
            TOKENS.labels(provider, model, "out", tenant).inc(tout)
            if meta.get("tokens_estimated"):
                TOKENS_EST.labels(provider, "in").inc(tin); TOKENS_EST.labels(provider, "out").inc(tout)
            c = costs.cost(provider, meta.get("model") or "", tin, tout)
            COST.labels(provider, model, tenant).inc(c.usd)
            if not c.priced:
                UNPRICED.labels(provider, model).inc()
    elif st == "llm.fallback":
        LLM_FALLBACK.labels(clean(meta.get("from")), clean(meta.get("to"))).inc()
    elif st == "guardrails.input":
        if status == "blocked":
            GUARD_BLOCK.labels("input", clean(meta.get("reason")), tenant).inc()
        if meta.get("pii_masked"):
            PII.labels("question").inc()
    elif st == "guardrails.output":
        action = clean(meta.get("action"))
        if action == "refuse":
            GUARD_BLOCK.labels("output", clean(meta.get("reason") or "ungrounded"), tenant).inc()
        elif action in ("rewrite", "flag"):
            GUARD_REWRITE.labels(action, tenant).inc()
        if meta.get("pii"):
            PII.labels("answer").inc()
    elif st == "guardrails.context":
        n = len(meta.get("dropped") or [])
        if n:
            CTX_DROPPED.labels(tenant).inc(n)
            GUARD_BLOCK.labels("context", "injection", tenant).inc()
    elif st == "cache.answer":
        ANSWER_CACHE.labels(tenant, "hit" if meta.get("hit") else "miss").inc()
    elif st == "cache.fallback":
        CACHE_FALLBACK.labels(clean(meta.get("op"))).inc()
    elif st.startswith("breaker."):
        dep = clean(st.split(".")[1])
        if st.endswith(".rejected"):
            BREAKER_REJECT.labels(dep).inc()
        else:
            BREAKER_CHANGE.labels(dep, clean(meta.get("to"))).inc()
    elif st.startswith("dep.") and st.endswith(".failed"):
        DEP_FAIL.labels(clean(st.split(".")[1])).inc()
    elif st == "gateway" and status == "blocked":
        decision = clean(meta.get("decision"))
        GATEWAY.labels(decision).inc()
        if decision == "rate_limited":
            RATE_LIMITED.labels(clean(meta.get("scope_name")), tenant).inc()
    # cost accounting per trace (recorder pops it when the answer is recorded)
    if st.startswith("llm.") and st != "llm.fallback" and status == "ok":
        from . import recorder
        recorder.add_llm_call(rec.get("trace_id"), st[4:], meta)


# ------------------------------------------------------------------ scrape-time values

class _Live:
    """Breakers, cache counters, today's cost per bank and the latest answer-eval scores."""
    _eval_cache: dict = {"t": 0.0, "rows": []}
    _cost_cache: dict = {"t": 0.0, "rows": []}

    def collect(self):
        from .. import cache, resilience
        st = GaugeMetricFamily("rag_breaker_state", "Circuit breaker state: 0 closed, 1 half open, 2 open",
                               labels=["dependency"])
        trips = CounterMetricFamily("rag_breaker_trips", "Times each breaker opened (since start)", labels=["dependency"])
        for dep, b in (resilience.states() or {}).items():
            st.add_metric([clean(dep)], {"closed": 0, "half_open": 1, "open": 2}.get(b.get("state"), 0))
            trips.add_metric([clean(dep)], b.get("trips") or 0)
        yield st
        yield trips
        cs = CounterMetricFamily("rag_cache_events", "Cache events since start (hit, miss, store, skip)",
                                 labels=["kind", "event"])
        for kind, ev in (cache.stats() or {}).items():
            for e, n in ev.items():
                cs.add_metric([clean(kind), clean(e)], n)
        yield cs
        now = time.time()
        if now - self._cost_cache["t"] > 15:
            try:
                from . import opsdb
                self._cost_cache["rows"] = opsdb.cost_today_by_tenant() if settings.cost_tracking else []
            except Exception:
                OBS_ERRORS.labels("scrape_cost").inc()
            self._cost_cache["t"] = now
        cd = GaugeMetricFamily("rag_cost_today_usd", "LLM cost so far in the current report day (REPORT_UTC_OFFSET)",
                               labels=["tenant"])
        qd = GaugeMetricFamily("rag_queries_today", "Questions recorded in the current report day", labels=["tenant"])
        agg: dict = {}
        for r in self._cost_cache["rows"]:
            t = tenant_label(r["tenant_id"])
            a = agg.setdefault(t, [0.0, 0])
            a[0] += r["cost_usd"] or 0; a[1] += r["queries"] or 0
        for t, (c, q) in agg.items():
            cd.add_metric([t], c); qd.add_metric([t], q)
        yield cd
        yield qd
        if now - self._eval_cache["t"] > 30:
            self._eval_cache["rows"] = _latest_eval_scores()
            self._eval_cache["t"] = now
        ev = GaugeMetricFamily("rag_eval_score", "Latest saved answer-eval score (scripts/eval_answers.py)",
                               labels=["set", "judge", "metric"])
        ts = GaugeMetricFamily("rag_eval_run_timestamp_seconds", "When the latest answer-eval run was saved",
                               labels=["set", "judge"])
        for row in self._eval_cache["rows"]:
            for m, v in row["scores"].items():
                ev.add_metric([row["set"], row["judge"], m], v)
            ts.add_metric([row["set"], row["judge"]], row["ts"])
        yield ev
        yield ts


def _latest_eval_scores() -> list[dict]:
    out = []
    d = Path(settings.eval_runs_dir)
    for p in sorted(d.glob("latest-*.json")) if d.exists() else []:
        try:
            run = json.loads(p.read_text(encoding="utf-8"))
            s = run.get("summary") or {}
            scores = {k: float(v) for k, v in s.items() if isinstance(v, (int, float)) and not k.endswith("_n") and k != "n"}
            out.append({"set": clean(run.get("set")), "judge": clean(run.get("judge")), "scores": scores,
                        "ts": float(run.get("ts") or p.stat().st_mtime)})
        except Exception:
            continue
    return out


REGISTRY.register(_Live())


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


# ------------------------------------------------------------------ HTTP middleware

class MetricsMiddleware:
    """Outermost ASGI layer: counts every HTTP request by route template, method and status."""

    def __init__(self, app, fastapi_app=None):
        self.app = app
        self.fastapi_app = fastapi_app
        self._routes: dict = {}
        self._lock = threading.Lock()

    def _template(self, scope) -> str:
        path = scope.get("path", "")
        if not path.startswith("/api") and path not in ("/", "/metrics"):
            return "/static" if path.startswith("/static") else "other"
        app = self.fastapi_app
        if app is None:
            return "other"
        from starlette.routing import Match
        for r in app.router.routes:
            try:
                m, _ = r.matches({**scope, "type": "http"})
            except Exception:
                continue
            if m == Match.FULL:
                return getattr(r, "path", "other")
        return "unmatched"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not settings.metrics:
            return await self.app(scope, receive, send)
        route, method = self._template(scope), scope.get("method", "GET")
        status = {"code": 500}
        t0 = time.perf_counter()

        async def send_wrap(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        HTTP_INFLIGHT.labels(route).inc()
        try:
            await self.app(scope, receive, send_wrap)
        finally:
            HTTP_INFLIGHT.labels(route).dec()
            HTTP_REQ.labels(route, method, str(status["code"])).inc()
            HTTP_LAT.labels(route, method).observe(time.perf_counter() - t0)


def install():
    """Register the span observer (idempotent)."""
    from ..tracing import add_observer
    add_observer(on_span)

install()
