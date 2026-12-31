"""FastAPI app.

    uvicorn app.api.main:app --reload --port 8000

    POST /api/auth/login     {username, password} -> {access_token, user}      (demo logins: README)
    GET  /api/me             the logged-in user: tenant, role, clearance, readable topics
    POST /api/ask            question (+ version / as_of) -> answer, citations, trace id  [JWT]
    POST /api/chat           phase 4 agent: routes to documents / knowledge graph / SQL, corrective
                             retrieval, follow-up memory per conversation_id               [JWT]
    GET  /api/chat/{id}      the turns of one of your conversations                       [JWT]
    GET  /api/trace/{id}     a trace of your own tenant (your own, or any for AUDITOR/COMPLIANCE)
    GET  /api/audit          your tenant's audit log (AUDITOR, COMPLIANCE_OFFICER)
    GET  /api/health         index status (no auth, no tenant data)
    GET  /                   chat page

Every /api route except login and health needs `Authorization: Bearer <token>`. The tenant and
role used for retrieval come from the verified token and the user directory, never from the
request body.

Phase 5: app.gateway.middleware.GatewayMiddleware runs in front of every /api route: request id
(X-Request-ID), body size limit (413), JWT check (401), rate limits per user, per tenant and per
login IP (429 with Retry-After). Answers carry `guardrails`, `cache`, `models` and `degraded`.
A dependency that is down (its circuit open) gives 503 with the dependency's name.
    GET  /api/health         also: breakers, cache, rate limits, models (no tenant data)

Phase 6 (evaluation and monitoring):
    GET  /metrics                     Prometheus text format (METRICS_TOKEN set -> Bearer token needed)
    GET  /api/costs?days=&group_by=   your bank's LLM cost: total and by day, user, role, endpoint or model
    GET  /api/costs/queries?limit=    your bank's latest answered questions with tokens and cost
    POST /api/feedback                {trace_id, rating: up|down, comment?} on one of your own answers
    GET  /api/feedback                your bank's feedback, up-rate by day
    GET  /api/quality/samples         your bank's sampled live answers with their faithfulness score
The cost, feedback and sample readers are COST_READER_ROLES (default SUPER_ADMIN, AUDITOR,
COMPLIANCE_OFFICER) of the same bank; the tenant always comes from the token. Answers carry `cost`.
"""
from __future__ import annotations
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import cache, rag, resilience, store
from ..config import settings
from ..gateway.middleware import GatewayMiddleware
from ..generation.factory import primary_generator
from ..retrieval import retriever
from ..security import audit, auth
from ..security.principal import Principal
from ..tracing import load_trace
from ..observability import costs as cost_table, metrics, opsdb, recorder
from ..safety import pii
from .dashboard_api import router as dashboard_router
from .deps import TENANT_READERS, current_user

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="RBI RAG", version="0.7.0 (phase 7)")
app.add_middleware(GatewayMiddleware)
app.add_middleware(metrics.MetricsMiddleware, fastapi_app=app)   # added last = outermost: counts gateway refusals too
app.mount("/static", StaticFiles(directory=STATIC), name="static")
# phase 7: the logged-in user and TENANT_READERS (may open any trace / the audit log of their tenant)
# live in deps.py, shared with the dashboard's read APIs (dashboard_api.py)
app.include_router(dashboard_router)


def gateway(request: Request):
    """The gateway runs as middleware (app.gateway.middleware); this stays as a per-route hook."""
    return None


@app.exception_handler(resilience.BreakerOpen)
def _breaker_open(request: Request, e: resilience.BreakerOpen):
    return JSONResponse({"error": "dependency_unavailable", "dependency": e.name,
                         "detail": f"{e.name} is temporarily unavailable; try again in {max(1, round(e.retry_in))} s"},
                        status_code=503, headers={"Retry-After": str(max(1, round(e.retry_in)))})


@app.exception_handler(resilience.DependencyError)
def _dep_error(request: Request, e: resilience.DependencyError):
    return JSONResponse({"error": "dependency_unavailable", "dependency": e.name,
                         "detail": f"{e.name} did not answer (after {e.attempts} attempt(s)); try again shortly"},
                        status_code=503)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=20)
    mode: Literal["hybrid", "dense", "sparse"] | None = None  # retrieval mode, default RETRIEVAL_MODE
    # auto: in-force documents, unless the question asks about history | current | all
    version: Literal["auto", "current", "all"] | None = None
    as_of: date | None = None  # answer as of this date: superseded circulars count until replaced


class Citation(BaseModel):
    n: int
    doc_id: str
    ref_no: str
    title: str
    doc_type: str
    issue_date: str
    status: str
    page: int
    paragraph: str | None = None
    section: str | None = None
    score: float
    snippet: str
    tenant_id: str | None = None
    private: bool = False
    superseded_by_ref: str | None = None
    superseded_on: str | None = None


class AskResponse(BaseModel):
    trace_id: str
    question: str
    answer: str
    knows: bool
    citations: list[Citation]
    retrieved: list[dict]
    retrieval: dict
    generator: dict
    user: dict
    latency_ms: float
    # phase 5
    guardrails: dict | None = None
    cache: dict | None = None
    degraded: list = []
    request_id: str | None = None
    blocked: bool = False


# the dashboard loads only its own script and styles (inline style attributes are used for chart sizes)
PAGE_HEADERS = {"Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                           "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


@app.get("/")
def index():
    """Phase 7: the tabbed client dashboard (Chat, Overview, Quality, Retrieval, Models, Reliability,
    Traces, Admin). Plain HTML and JS from /static, no build step and no CDN."""
    return FileResponse(STATIC / "dashboard.html", headers=PAGE_HEADERS)


@app.get("/classic")
def classic():
    """The phase 6 single chat page."""
    return FileResponse(STATIC / "index.html")


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request, _=Depends(gateway)):
    ip = request.client.host if request.client else None
    try:
        pr = auth.authenticate(req.username, req.password)
    except auth.AuthError as e:
        audit.write("login_failed", username=req.username[:80], ip=ip, reason=str(e))
        raise HTTPException(401, "invalid username or password")
    token, ttl = auth.issue_token(pr)
    audit.write("login", user_id=pr.user_id, tenant_id=pr.tenant_id, role=pr.role, ip=ip)
    return {"access_token": token, "token_type": "bearer", "expires_in": ttl, "user": pr.public()}


@app.get("/api/auth/demo-users")
def demo_users():
    """The seeded demo logins (names, tenants, roles; never passwords). Demo only."""
    return {"users": auth.demo_logins()}


@app.get("/api/me")
def me(user: Principal = Depends(current_user)):
    return user.public()


@app.post("/api/ask", response_model=AskResponse)
def ask(req: AskRequest, user: Principal = Depends(current_user), _=Depends(gateway)):
    # sync endpoint: FastAPI runs it in a worker thread, so blocking I/O is fine
    try:
        return rag.answer(req.question, req.top_k, principal=user, mode=req.mode,
                          version=None if req.version == "auto" else req.version,
                          as_of=req.as_of.isoformat() if req.as_of else None)
    except retriever.IndexMissing as e:
        raise HTTPException(503, str(e))


class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    # the client's id for the conversation; the server scopes it to the user (tenant:user:id)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    top_k: int | None = Field(default=None, ge=1, le=20)
    version: Literal["auto", "current", "all"] | None = None
    as_of: date | None = None


@app.post("/api/chat")
def chat(req: ChatRequest, user: Principal = Depends(current_user), _=Depends(gateway)):
    from ..agent import supervisor
    try:
        return supervisor.run(req.question, user, conversation_id=req.conversation_id, top_k=req.top_k,
                              version=None if req.version == "auto" else req.version,
                              as_of=req.as_of.isoformat() if req.as_of else None)
    except retriever.IndexMissing as e:
        raise HTTPException(503, str(e))


@app.get("/api/chat/{conversation_id}")
def chat_history(conversation_id: str, user: Principal = Depends(current_user)):
    from ..agent import supervisor
    return {"conversation_id": conversation_id, "turns": supervisor.history(user, conversation_id)}


@app.get("/api/trace/{trace_id}")
def trace(trace_id: str, user: Principal = Depends(current_user)):
    recs = load_trace(trace_id)
    head = next((r for r in recs if r.get("type") == "trace"), None)
    allowed = head is not None and str(head.get("tenant_id")) == user.tenant_id and (
        str(head.get("user_id")) == user.user_id or user.role in TENANT_READERS)
    if not allowed:  # 404 either way: don't tell other tenants which trace ids exist
        if head is not None:
            audit.write("access_denied", user_id=user.user_id, tenant_id=user.tenant_id, role=user.role,
                        resource=f"trace/{trace_id}")
        raise HTTPException(404, "trace not found")
    return {"trace_id": trace_id, "records": recs}


@app.get("/api/audit")
def audit_log(limit: int = 100, action: str | None = None, user: Principal = Depends(current_user)):
    if user.role not in TENANT_READERS:
        audit.write("access_denied", user_id=user.user_id, tenant_id=user.tenant_id, role=user.role,
                    resource="audit")
        raise HTTPException(403, "only auditors and compliance officers can read the audit log")
    entries = audit.read(user.tenant_id, 100000 if action else min(max(limit, 1), 1000))
    if action:  # phase 7: the Admin tab filters by action
        entries = [e for e in entries if e.get("action") == action][-min(max(limit, 1), 1000):]
    return {"tenant_id": user.tenant_id, "entries": entries}


def _cost_reader(user: Principal, resource: str):
    roles = {r.strip().upper() for r in settings.cost_reader_roles.split(",") if r.strip()}
    if user.role not in roles:
        audit.write("access_denied", user_id=user.user_id, tenant_id=user.tenant_id, role=user.role, resource=resource)
        raise HTTPException(403, f"only {', '.join(sorted(roles))} of your bank can read this")


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(request: Request):
    if not settings.metrics:
        raise HTTPException(404, "metrics are off (METRICS=false)")
    if settings.metrics_token:
        import hmac
        got = request.headers.get("authorization", "")
        if not hmac.compare_digest(got.encode(), f"Bearer {settings.metrics_token}".encode()):
            raise HTTPException(401, "metrics need the scrape token", headers={"WWW-Authenticate": "Bearer"})
    body, ctype = metrics.render()
    return Response(body, media_type=ctype)


@app.get("/api/costs")
def cost_report(days: int = 30, group_by: Literal["day", "user", "role", "endpoint", "model"] = "day",
                user: Principal = Depends(current_user)):
    _cost_reader(user, "costs")
    rep = opsdb.cost_summary(user.tenant_id, min(max(days, 1), 366), group_by)
    fx = cost_table.inr_per_usd()
    if fx:
        for g in [rep["total"], *rep["groups"]]:
            g["cost_inr"] = round((g.get("cost_usd") or 0) * fx, 4)
    t = cost_table.table()
    return {"tenant_id": user.tenant_id, "days": days, "group_by": group_by, "currency": t.get("currency"),
            "inr_per_usd": fx, "day_offset": settings.report_utc_offset,
            "prices": {"path": str(settings.prices_path), "note": t.get("_note"),
                       "examples": cost_table.info()["examples"]}, **rep}


@app.get("/api/costs/queries")
def cost_queries(limit: int = 50, user_id: str | None = None, user: Principal = Depends(current_user)):
    _cost_reader(user, "costs")
    return {"tenant_id": user.tenant_id,
            "queries": opsdb.recent_costs(user.tenant_id, min(max(limit, 1), 500), user_id)}


class FeedbackRequest(BaseModel):
    trace_id: str = Field(pattern=r"^[0-9a-f]{8,32}$")
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=500)


@app.post("/api/feedback")
def feedback(req: FeedbackRequest, user: Principal = Depends(current_user)):
    """Thumbs up or down on one of your own answers (by its trace id)."""
    owner = opsdb.trace_owner(req.trace_id) if settings.cost_tracking else None
    if owner is None:  # ledger off or an old answer: fall back to the trace header
        head = next((r for r in load_trace(req.trace_id) if r.get("type") == "trace"), None)
        owner = {"tenant_id": head.get("tenant_id"), "user_id": head.get("user_id")} if head else None
    if owner is None or str(owner.get("tenant_id")) != str(user.tenant_id) or str(owner.get("user_id")) != str(user.user_id):
        if owner is not None:
            audit.write("access_denied", user_id=user.user_id, tenant_id=user.tenant_id, role=user.role,
                        resource=f"feedback/{req.trace_id}")
        raise HTTPException(404, "answer not found")  # same reply either way: don't confirm other trace ids
    comment = pii.mask(req.comment.strip())[:500] if req.comment and req.comment.strip() else None
    out = opsdb.put_feedback(req.trace_id, user.user_id, user.tenant_id, user.role, req.rating, comment)
    recorder.on_feedback(req.trace_id, user.tenant_id, req.rating)
    audit.write("feedback", trace_id=req.trace_id, user_id=user.user_id, tenant_id=user.tenant_id, role=user.role,
                rating=req.rating, comment=bool(comment))
    return {"ok": True, **out}


@app.get("/api/feedback")
def feedback_report(limit: int = 100, days: int = 30, user: Principal = Depends(current_user)):
    _cost_reader(user, "feedback")
    return {"tenant_id": user.tenant_id, **opsdb.feedback_list(user.tenant_id, min(max(limit, 1), 1000), days)}


@app.get("/api/quality/samples")
def quality_samples(limit: int = 50, days: int = 30, text: bool = False, user: Principal = Depends(current_user)):
    _cost_reader(user, "quality")
    return {"tenant_id": user.tenant_id, "summary": opsdb.sample_summary(user.tenant_id, days),
            "samples": opsdb.samples(user.tenant_id, min(max(limit, 1), 500), with_text=text)}


@app.get("/api/health")
def health():
    try:
        meta = retriever.index_info()
    except retriever.IndexMissing:
        meta = None
    gen = primary_generator()
    if meta:  # counts only: no document ids (private ones included) on this unauthenticated route
        meta = {k: v for k, v in meta.items() if k != "last_run"}
        meta["last_run"] = {k: (len(v) if isinstance(v, (list, dict)) else v)
                            for k, v in (retriever.index_info().get("last_run") or {}).items()}
    return {
        "status": "ok" if meta else "no_index",
        "index": meta,
        "points": store.count() if meta else 0,
        "qdrant": settings.qdrant_url or "local",
        "generator": {"backend": gen.name, "model": gen.model},
        "min_score": retriever.min_score() if meta else None,
        "retrieval": {"mode": settings.retrieval_mode, "reranker": retriever.reranker_info() if meta else None,
                      "candidates": settings.candidates, "rrf_k": settings.rrf_k,
                      "status_prior": settings.status_prior, "max_per_doc": settings.max_per_doc,
                      "version_mode": settings.version_mode,
                      "hnsw": {"m": settings.hnsw_m, "ef_construct": settings.hnsw_ef_construct,
                               "ef": settings.hnsw_ef}},
        "auth": {"jwt": "HS256", "secret_configured": bool(settings.jwt_secret)},
        "agent": _agent_health(),
        "safety": _safety_health(),
        "observability": {"metrics": settings.metrics, "metrics_token": bool(settings.metrics_token),
                          "cost_tracking": settings.cost_tracking, "prices": cost_table.info()["models"],
                          "online_eval_sample_rate": settings.online_eval_sample_rate},
    }


def _safety_health() -> dict:
    from ..gateway.ratelimit import limiter
    from ..llm.router import models
    r = models()
    return {"guardrails": settings.guardrails, "grounding": {"min": settings.grounding_min, "action": settings.grounding_action},
            "models": [{"provider": p.name, "model": p.model, "fast_model": p.fast_model} for p in r.providers]
                      + [{"provider": "extractive", "model": "sentence-overlap"}],
            "breakers": resilience.states(), "cache": cache.info(),
            "rate_limits": {"enabled": settings.rate_limits, "backend": limiter()._store().name,
                            "user": f"{settings.rate_user_per_min:g}/min, burst {settings.rate_user_burst}",
                            "tenant": f"{settings.rate_tenant_per_min:g}/min, burst {settings.rate_tenant_burst}",
                            "login": f"{settings.rate_login_per_min:g}/min per IP, burst {settings.rate_login_burst}"},
            "max_body_bytes": settings.max_body_bytes}


def _agent_health() -> dict:
    try:
        from ..agent import kg, sql_tool
        from ..agent.llm import agent_llm
        g = kg.stats()
        return {"router": settings.router, "llm": bool(agent_llm()), "crag_max_retries": settings.crag_max_retries,
                "graph": {"backend": g["backend"], "nodes": sum(g["nodes"].values()), "edges": sum(g["edges"].values())},
                "sql": {"backend": sql_tool.status().get("backend")}}
    except Exception as e:
        return {"error": f"{type(e).__name__}"}


@app.on_event("shutdown")
def _close():
    store.close()
