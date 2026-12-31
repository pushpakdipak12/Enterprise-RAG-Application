"""Shared API dependencies: the logged-in user and the role sets that gate tenant-wide reads."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..config import settings
from ..security import audit, auth
from ..security.principal import Principal

bearer = HTTPBearer(auto_error=False)
# may open any trace and the audit log of their own tenant (others: only their own traces)
TENANT_READERS = {"AUDITOR", "COMPLIANCE_OFFICER"}


def roles(csv: str) -> set[str]:
    return {r.strip().upper() for r in (csv or "").split(",") if r.strip()}


def current_user(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Principal:
    pr = getattr(request.state, "principal", None)
    if pr is not None:  # the gateway already verified the token
        return pr
    if cred is None or cred.scheme.lower() != "bearer":
        raise HTTPException(401, "log in first", headers={"WWW-Authenticate": "Bearer"})
    try:
        return auth.verify_token(cred.credentials)
    except auth.AuthError as e:
        raise HTTPException(401, str(e), headers={"WWW-Authenticate": "Bearer"})


def require(user: Principal, allowed: set[str], resource: str, what: str = "this"):
    """403 (and an audit entry) unless the user's role is in `allowed`."""
    if user.role not in allowed:
        audit.write("access_denied", user_id=user.user_id, tenant_id=user.tenant_id, role=user.role, resource=resource)
        raise HTTPException(403, f"only {', '.join(sorted(allowed))} of your bank can read {what}")


def dashboard_roles() -> set[str]:
    return roles(settings.dashboard_roles)


def admin_roles() -> set[str]:
    return roles(settings.admin_roles)
