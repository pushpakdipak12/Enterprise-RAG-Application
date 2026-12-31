"""The API gateway, as one ASGI middleware in front of every /api route.

For each request, in this order:
1. Request id: the client's X-Request-ID if it looks like one (8-64 of A-Z a-z 0-9 . _ -), else a
   new one. It is sent back in X-Request-ID, written on the trace header and on audit entries.
2. Size limit: a body over MAX_BODY_BYTES (16 KB) gets 413 before the app reads it, whether the
   client sent Content-Length or not.
3. Authentication: every /api route except login, health and the demo-login list needs a valid
   Bearer token, checked here (signature, expiry, issuer, audience, the user still in the
   directory). Bad or missing token: 401. The verified Principal is handed to the endpoint, which
   uses it as before; tenant and role still come only from the token.
4. Rate limits (token buckets, ratelimit.py): login per client IP; everything else per user, then
   per tenant. Over the limit: 429 with Retry-After, X-RateLimit-* headers and a JSON body that
   says which limit and when to retry.
Every request gets a `gateway` stage on its trace (decision, buckets, latency); a refused request
gets a trace of its own (kind "gateway") and an audit entry (`rate_limited`, `request_too_large`,
`unauthorized`).
"""
from __future__ import annotations
import json, re, time, uuid

from ..config import settings
from ..security import audit
from ..tracing import set_request, stage, start_trace
from . import ratelimit

PUBLIC = {"/api/health", "/api/auth/demo-users"}
LOGIN = "/api/auth/login"
_RID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class _TooLarge(Exception):
    pass


class GatewayMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api"):
            return await self.app(scope, receive, send)
        t0 = time.perf_counter()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        rid = headers.get("x-request-id", "")
        rid = rid if _RID.match(rid) else uuid.uuid4().hex[:16]
        path, method = scope["path"], scope["method"]
        ip = (scope.get("client") or ("unknown", 0))[0]
        info = {"request_id": rid, "path": path, "method": method, "start": time.time()}
        extra_headers: dict = {"X-Request-ID": rid}

        # 2. size limit
        body = b""
        if method in ("POST", "PUT", "PATCH"):
            try:
                declared = int(headers.get("content-length") or 0)
            except ValueError:
                declared = 0
            try:
                if declared > settings.max_body_bytes:
                    raise _TooLarge()
                more = True
                while more:
                    msg = await receive()
                    if msg["type"] == "http.disconnect":
                        return
                    body += msg.get("body", b"")
                    more = msg.get("more_body", False)
                    if len(body) > settings.max_body_bytes:
                        raise _TooLarge()
            except _TooLarge:
                return await self._refuse(send, 413, "request_too_large",
                                          f"the request body is over the {settings.max_body_bytes}-byte limit",
                                          info, extra_headers, t0, ip=ip, declared=declared)

        async def replay():
            nonlocal body
            b, body = body, b""
            return {"type": "http.request", "body": b, "more_body": False}

        # 3. authentication, 4. rate limits
        lim = ratelimit.limiter()
        pr = None
        decisions = []
        if path == LOGIN:
            if settings.rate_limits:
                d = lim.check_login(ip)
                decisions.append(d)
        elif path not in PUBLIC:
            auth = headers.get("authorization", "")
            if not auth.lower().startswith("bearer "):
                return await self._refuse(send, 401, "unauthorized", "log in first", info,
                                          {**extra_headers, "WWW-Authenticate": "Bearer"}, t0, ip=ip, audit_it=False)
            from ..security import auth as authmod
            try:
                pr = authmod.verify_token(auth.split(" ", 1)[1].strip())
            except authmod.AuthError as e:
                return await self._refuse(send, 401, "unauthorized", str(e), info,
                                          {**extra_headers, "WWW-Authenticate": "Bearer"}, t0, ip=ip)
            scope.setdefault("state", {})["principal"] = pr
            if settings.rate_limits:
                decisions = lim.check_principal(pr)
        info["buckets"] = [d.public() for d in decisions]
        for d in decisions:
            extra_headers.update(d.headers())
        refused = next((d for d in decisions if not d.allowed), None)
        if refused:
            info["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            msg = {"user": "You're sending questions faster than your limit allows.",
                   "tenant": "Your bank's users are sending questions faster than its limit allows.",
                   "login": "Too many login attempts from this address."}[refused.scope]
            return await self._refuse(send, 429, "rate_limited", f"{msg} Try again in {max(1, round(refused.retry_after_s))} s.",
                                      info, extra_headers, t0, pr=pr, ip=ip, scope_name=refused.scope,
                                      retry_after_s=round(refused.retry_after_s, 2),
                                      limit=f"{refused.limit_per_min:g}/min, burst {refused.burst}")
        info["decision"] = "allowed"
        info["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        set_request(rid, info)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                hs = list(message.get("headers", []))
                hs += [(k.encode("latin-1"), str(v).encode("latin-1")) for k, v in extra_headers.items()]
                message = {**message, "headers": hs}
            await send(message)

        try:
            await self.app(scope, replay if method in ("POST", "PUT", "PATCH") else receive, send_with_headers)
        finally:
            set_request(None, None)

    async def _refuse(self, send, status: int, code: str, detail: str, info: dict, headers: dict, t0: float,
                      pr=None, ip=None, audit_it: bool = True, **fields):
        info = {**info, "decision": code, "status": status, **fields,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        set_request(info["request_id"], None)
        tid = start_trace(tenant_id=getattr(pr, "tenant_id", None), user_id=getattr(pr, "user_id", None),
                          role=getattr(pr, "role", None), kind="gateway")
        with stage("gateway", input=f"{info['method']} {info['path']}") as s:
            s.status = "blocked"
            s.note(**{k: v for k, v in info.items() if k not in ("start",)})
        if audit_it:
            audit.write(code, trace_id=tid, user_id=getattr(pr, "user_id", None), tenant_id=getattr(pr, "tenant_id", None),
                        role=getattr(pr, "role", None), ip=ip, path=info["path"], status=status,
                        **{k: v for k, v in fields.items() if k in ("scope_name", "retry_after_s", "limit", "declared")})
        set_request(None, None)
        body = {"error": code, "detail": detail, "request_id": info["request_id"], "trace_id": tid}
        if status == 429:
            body.update({"scope": fields.get("scope_name"), "retry_after_s": fields.get("retry_after_s"),
                         "limit": fields.get("limit")})
        raw = json.dumps(body).encode("utf-8")
        hs = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
        hs += [(k.encode("latin-1"), str(v).encode("latin-1")) for k, v in headers.items()]
        await send({"type": "http.response.start", "status": status, "headers": hs})
        await send({"type": "http.response.body", "body": raw})
