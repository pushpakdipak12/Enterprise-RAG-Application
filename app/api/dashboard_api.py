"""Phase 7: read APIs behind the tabbed client dashboard.

    GET /api/dashboard/tabs                    which tabs and sections your role may open
    GET /api/dashboard/overview?days=          your bank: queries per day, p50/p95 latency, error rate, cost
    GET /api/dashboard/quality?days=           eval scores (shared test sets), feedback, live samples
    GET /api/dashboard/retrieval?days=         cache hit rate, CRAG retries, top documents, no-answer rate
    GET /api/dashboard/models?days=            calls, tokens and cost per model, fallbacks
    GET /api/dashboard/reliability?days=       breaker trips, dependency failures, timeouts, 429s, 503s
    GET /api/dashboard/evaluation/offline      saved test-set runs: retrieval, routing, generation metrics,
                                               hallucination rate, latency and cost per run, with history
    GET /api/dashboard/evaluation/live?hours=  the same from your bank's real questions in the last hours,
                                               plus the answer and embedding cache (the page polls it)
    GET /api/dashboard/traces?q=&status=&kind=&min_ms=&days=&limit=&before=&mine=
                                               the trace list (yours; your bank's for AUDITOR and
                                               COMPLIANCE_OFFICER), failed ones flagged
    GET /api/dashboard/traces/{trace_id}       one trace as a stage tree (same access as /api/trace)
    GET /api/admin/users | roles | acl | documents      your bank's users, the roles, your bank's ACL,
                                               shared + your bank's documents and versions (metadata)
    GET /api/documents/{doc_id}                one document's metadata and version chain, if your
                                               role may read it (the chat's source preview)

The tenant is always the verified user's (the gateway checks the JWT). The ops tabs are open to
DASHBOARD_ROLES and the admin tab to ADMIN_ROLES (both default SUPER_ADMIN, AUDITOR,
COMPLIANCE_OFFICER); everyone gets Chat and their own traces. A refused read is a 403 and an
`access_denied` audit entry; a trace or document you may not open is a 404, whoever owns it.
"""
from __future__ import annotations
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from ..dashboard import admin, evaluation, stats
from ..security import audit
from ..security.principal import Principal
from ..tracing import load_trace
from .deps import TENANT_READERS, admin_roles, current_user, dashboard_roles, require

router = APIRouter()
Days = Query(14, ge=1, le=366)

OPS_TABS = ["overview", "evaluation", "quality", "retrieval", "models", "reliability"]


@router.get("/api/dashboard/tabs")
def tabs(user: Principal = Depends(current_user)):
    ops = user.role in dashboard_roles()
    adm = user.role in admin_roles()
    allowed = ["chat", *(OPS_TABS if ops else []), "traces", *(["admin"] if adm else [])]
    return {"user": user.public(), "tabs": allowed,
            "traces_scope": "tenant" if user.role in TENANT_READERS else "own",
            "admin_sections": (["users", "roles", "acl", "documents"] + (["audit"] if user.role in TENANT_READERS else []))
            if adm else [],
            "documents_readable": bool(user.topics)}


def _ops(user: Principal, tab: str):
    require(user, dashboard_roles(), f"dashboard/{tab}", f"the {tab} tab")


@router.get("/api/dashboard/overview")
def overview(days: int = Days, user: Principal = Depends(current_user)):
    _ops(user, "overview")
    return stats.overview(user.tenant_id, days)


@router.get("/api/dashboard/quality")
def quality(days: int = Query(30, ge=1, le=366), user: Principal = Depends(current_user)):
    _ops(user, "quality")
    return stats.quality(user.tenant_id, days)


@router.get("/api/dashboard/retrieval")
def retrieval(days: int = Days, user: Principal = Depends(current_user)):
    _ops(user, "retrieval")
    return stats.retrieval(user.tenant_id, days, admin.visible_docs(user))


@router.get("/api/dashboard/models")
def models(days: int = Days, user: Principal = Depends(current_user)):
    _ops(user, "models")
    return stats.models(user.tenant_id, days)


@router.get("/api/dashboard/reliability")
def reliability(days: int = Days, user: Principal = Depends(current_user)):
    _ops(user, "reliability")
    return stats.reliability(user.tenant_id, days)


@router.get("/api/dashboard/evaluation/offline")
def evaluation_offline(user: Principal = Depends(current_user)):
    _ops(user, "evaluation")
    return evaluation.offline()


@router.get("/api/dashboard/evaluation/live")
def evaluation_live(hours: int = Query(24, ge=1, le=24 * 90), user: Principal = Depends(current_user)):
    _ops(user, "evaluation")
    # the per-question list follows the Traces tab's rule: the whole bank for AUDITOR and
    # COMPLIANCE_OFFICER, your own questions for everyone else; the totals are your bank's
    return evaluation.live(user.tenant_id, hours, None if user.role in TENANT_READERS else user.user_id)


@router.get("/api/dashboard/traces")
def trace_list(q: str = Query("", max_length=200), status: Literal["", "ok", "degraded", "error", "blocked"] = "",
               kind: Literal["", "ask", "agent", "gateway"] = "", min_ms: float | None = Query(None, ge=0),
               days: int = Query(30, ge=1, le=366), limit: int = Query(100, ge=1, le=500),
               before: float | None = None, mine: bool = False, user: Principal = Depends(current_user)):
    own = mine or user.role not in TENANT_READERS
    out = stats.traces(user.tenant_id, user.user_id if own else None, q, status, kind, min_ms, days, limit, before)
    out["index"] = stats.env_info()
    return out


@router.get("/api/dashboard/traces/{trace_id}")
def trace_detail(trace_id: str, user: Principal = Depends(current_user)):
    recs = load_trace(trace_id) if len(trace_id) <= 64 else []
    head = next((r for r in recs if r.get("type") == "trace"), None)
    allowed = head is not None and str(head.get("tenant_id")) == user.tenant_id and (
        str(head.get("user_id")) == user.user_id or user.role in TENANT_READERS)
    if not allowed:
        if head is not None:
            audit.write("access_denied", user_id=user.user_id, tenant_id=user.tenant_id, role=user.role,
                        resource=f"trace/{trace_id}")
        raise HTTPException(404, "trace not found")
    summary = stats.traceindex.index().get(trace_id)
    return {"trace_id": trace_id, "header": head, "summary": summary, "tree": stats.trace_tree(recs),
            "spans": sum(r.get("type") == "span" for r in recs)}


def _admin(user: Principal, section: str):
    require(user, admin_roles(), f"admin/{section}", "the admin tab")


@router.get("/api/admin/users")
def admin_users(user: Principal = Depends(current_user)):
    _admin(user, "users")
    return admin.users(user)


@router.get("/api/admin/roles")
def admin_roles_list(user: Principal = Depends(current_user)):
    _admin(user, "roles")
    return admin.roles(user)


@router.get("/api/admin/acl")
def admin_acl(user: Principal = Depends(current_user)):
    _admin(user, "acl")
    return admin.acl(user)


@router.get("/api/admin/documents")
def admin_documents(q: str = Query("", max_length=200), status: str = Query("", max_length=40),
                    private: bool | None = None, user: Principal = Depends(current_user)):
    _admin(user, "documents")
    return admin.documents(user, q, status, private)


@router.get("/api/documents/{doc_id}")
def document(doc_id: str, user: Principal = Depends(current_user)):
    d = admin.document_detail(user, doc_id[:64])
    if d is None:   # 404 whether it doesn't exist, is another bank's, or your role may not read it
        raise HTTPException(404, "document not found")
    return d
