"""Login and JWTs.

Demo accounts are real rows of app_users.csv (one per tenant and role we want to show),
with a bcrypt password hash in data/auth_users.json written by scripts/seed_users.py
(created on first use if missing). Plain passwords are never stored.

Tokens are HS256 JWTs signed with JWT_SECRET, carrying sub (user_id), tenant_id, role,
iss, aud, iat, exp and jti. On every request the token is verified (signature, expiry,
issuer, audience) and the user is looked up again, so a deactivated user or a changed
role takes effect at once; tenant and role always come from the directory, never from
the token alone.
"""
from __future__ import annotations
import hmac, json, logging, secrets, time, uuid
from functools import lru_cache

import bcrypt
import jwt

from ..config import settings
from .directory import directory
from .principal import Principal

log = logging.getLogger(__name__)
ALGORITHM = "HS256"

# (tenant_id, role) pairs that get a demo login; each picks the first active user with that role
DEMO_ACCOUNTS = [
    ("1", "COMPLIANCE_OFFICER"), ("1", "RISK_ANALYST"), ("1", "PRINCIPAL_OFFICER"), ("1", "CREDIT_MANAGER"),
    ("1", "BRANCH_OPS"), ("1", "AUDITOR"), ("1", "SUPER_ADMIN"),
    ("2", "COMPLIANCE_OFFICER"), ("2", "BRANCH_OPS"),
    ("3", "COMPLIANCE_OFFICER"), ("3", "BRANCH_MANAGER"),
    ("4", "COMPLIANCE_OFFICER"), ("5", "RISK_ANALYST"), ("6", "IT_SECURITY"),
]


class AuthError(Exception):
    pass


# ---------------------------------------------------------------- passwords

def hash_password(pw: str, rounds: int | None = None) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds or settings.bcrypt_rounds)).decode()


def check_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


_DUMMY = None


def _dummy_hash() -> str:  # compared against when the user doesn't exist, so timing doesn't tell
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password(secrets.token_hex(8))
    return _DUMMY


# ---------------------------------------------------------------- demo user store

def seed_users(password: str | None = None, rounds: int | None = None) -> list[dict]:
    d = directory()
    out, used = [], set()
    for tenant, role in DEMO_ACCOUNTS:
        u = next((u for u in sorted(d.users.values(), key=lambda u: u.user_id)
                  if u.tenant_id == tenant and u.role == role and u.is_active and u.user_id not in used), None)
        if not u:
            continue
        used.add(u.user_id)
        out.append({"username": u.employee_code.lower(), "email": u.email, "user_id": u.user_id,
                    "password_hash": hash_password(password or settings.demo_password, rounds)})
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.auth_users_path.write_text(json.dumps({"users": out}, indent=1), encoding="utf-8")
    _accounts.cache_clear()
    return out


@lru_cache(maxsize=1)
def _accounts() -> dict[str, dict]:
    if not settings.auth_users_path.exists():
        seed_users()
    rows = json.loads(settings.auth_users_path.read_text(encoding="utf-8"))["users"]
    out = {}
    for r in rows:
        out[r["username"].lower()] = r
        out[r["email"].lower()] = r
    return out


def demo_logins() -> list[dict]:
    d = directory()
    seen, out = set(), []
    for r in _accounts().values():
        if r["user_id"] in seen:
            continue
        seen.add(r["user_id"])
        u = d.users[r["user_id"]]
        out.append({"username": r["username"], "name": u.full_name, "tenant_id": u.tenant_id,
                    "tenant": d.tenants[u.tenant_id]["code"], "role": u.role})
    return sorted(out, key=lambda x: (x["tenant_id"], x["role"]))


def authenticate(username: str, password: str) -> Principal:
    acc = _accounts().get((username or "").strip().lower())
    ok = check_password(password or "", acc["password_hash"] if acc else _dummy_hash())
    if not acc or not ok:
        raise AuthError("invalid username or password")
    user = directory().users.get(acc["user_id"])
    if not user or not user.is_active:
        raise AuthError("account is not active")
    if directory().tenants[user.tenant_id]["status"] != "active":
        raise AuthError("tenant is not active")
    return Principal.for_user(user)


# ---------------------------------------------------------------- tokens

@lru_cache(maxsize=1)
def _secret() -> str:
    if settings.jwt_secret:
        if len(settings.jwt_secret) < 32:
            log.warning("JWT_SECRET is shorter than 32 characters; use a long random value")
        return settings.jwt_secret
    log.warning("JWT_SECRET is not set: using a random secret for this process "
                "(tokens stop working when the server restarts)")
    return secrets.token_urlsafe(48)


def issue_token(pr: Principal, ttl_min: int | None = None) -> tuple[str, int]:
    ttl = (ttl_min if ttl_min is not None else settings.jwt_ttl_min) * 60
    now = int(time.time())
    claims = {"sub": pr.user_id, "tenant_id": pr.tenant_id, "role": pr.role, "name": pr.name,
              "iss": settings.jwt_issuer, "aud": settings.jwt_audience, "iat": now, "nbf": now,
              "exp": now + ttl, "jti": uuid.uuid4().hex}
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM), ttl


def verify_token(token: str) -> Principal:
    try:
        c = jwt.decode(token, _secret(), algorithms=[ALGORITHM], audience=settings.jwt_audience,
                       issuer=settings.jwt_issuer, options={"require": ["exp", "iat", "sub", "tenant_id", "role"]})
    except jwt.ExpiredSignatureError:
        raise AuthError("token expired")
    except jwt.PyJWTError as e:
        raise AuthError(f"invalid token: {type(e).__name__}")
    user = directory().users.get(int(c["sub"])) if str(c["sub"]).isdigit() else None
    if not user or not user.is_active:
        raise AuthError("account is not active")
    # the token's tenant and role must still match the directory
    if not (hmac.compare_digest(str(c["tenant_id"]), user.tenant_id) and hmac.compare_digest(c["role"], user.role)):
        raise AuthError("token no longer matches the account; log in again")
    return Principal.for_user(user)
