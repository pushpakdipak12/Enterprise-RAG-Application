"""Token-bucket rate limits, in Redis (shared by every API process) or in memory (one process).

A bucket holds up to `burst` tokens and refills at `per_min / 60` tokens a second; a request
takes one token, and an empty bucket means 429 with Retry-After = the seconds until one token is
back. Buckets: one per user (RATE_USER_PER_MIN, RATE_USER_BURST), one per tenant shared by all
its users (RATE_TENANT_PER_MIN, RATE_TENANT_BURST), one per client IP for login
(RATE_LOGIN_PER_MIN, RATE_LOGIN_BURST). A request must pass every bucket that applies; the user
bucket is checked first so one heavy user is stopped before they drain their bank's bucket.

The Redis version is one Lua script (atomic: read, refill, take, write in one step), so two API
processes can't both take the last token. When Redis is down (the `redis` breaker), the limiter
uses memory, so a Redis outage never blocks or opens the API; the response says which one ran.
"""
from __future__ import annotations
import math, threading, time
from dataclasses import dataclass

from .. import resilience
from ..config import settings

LUA = """
local key = KEYS[1]
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local b = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(b[1])
local ts = tonumber(b[2])
if tokens == nil then tokens = burst; ts = now end
tokens = math.min(burst, tokens + math.max(0, now - ts) * rate)
local allowed = 0
if tokens >= cost then tokens = tokens - cost; allowed = 1 end
redis.call('HSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, math.ceil(burst / rate) + 60)
return {allowed, tostring(tokens)}
"""


@dataclass
class Decision:
    allowed: bool
    scope: str            # user | tenant | login
    key: str
    limit_per_min: float
    burst: int
    remaining: float
    retry_after_s: float
    backend: str

    def headers(self) -> dict:
        h = {"X-RateLimit-Scope": self.scope, "X-RateLimit-Limit": f"{self.limit_per_min:g}/min;burst={self.burst}",
             "X-RateLimit-Remaining": str(max(0, int(self.remaining)))}
        if not self.allowed:
            h["Retry-After"] = str(max(1, math.ceil(self.retry_after_s)))
        return h

    def public(self) -> dict:
        return {"allowed": self.allowed, "scope": self.scope, "limit_per_min": self.limit_per_min, "burst": self.burst,
                "remaining": round(self.remaining, 2), "retry_after_s": round(self.retry_after_s, 2),
                "backend": self.backend}


class MemoryBuckets:
    name = "memory"

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._b: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str, rate: float, burst: int, cost: float = 1.0) -> tuple[bool, float]:
        now = self.clock()
        with self._lock:
            tokens, ts = self._b.get(key, (float(burst), now))
            tokens = min(burst, tokens + max(0.0, now - ts) * rate)
            ok = tokens >= cost
            if ok:
                tokens -= cost
            self._b[key] = (tokens, now)
            if len(self._b) > 100_000:  # forget idle buckets
                self._b = dict(list(self._b.items())[-50_000:])
            return ok, tokens


class RedisBuckets:
    name = "redis"

    def __init__(self, url: str):
        import redis
        self.r = redis.Redis.from_url(url, socket_timeout=settings.redis_timeout_s,
                                      socket_connect_timeout=settings.redis_timeout_s)
        self.r.ping()
        self.script = self.r.register_script(LUA)

    def take(self, key, rate, burst, cost=1.0):
        allowed, tokens = resilience.call("redis", self.script, keys=[key], args=[rate, burst, time.time(), cost],
                                          retries=0)
        return bool(int(allowed)), float(tokens)


class RateLimiter:
    def __init__(self, store=None):
        self.memory = MemoryBuckets()
        self.store = store

    def _store(self):
        if self.store is None:
            self.store = self.memory
            if settings.redis_url:
                try:
                    self.store = RedisBuckets(settings.redis_url)
                except Exception:
                    self.store = self.memory
        return self.store

    def check(self, scope: str, ident: str, per_min: float, burst: int) -> Decision:
        rate = per_min / 60.0
        key = f"rag:v5:rl:{scope}:{ident}"
        st = self._store()
        try:
            ok, tokens = st.take(key, rate, burst)
            backend = st.name
        except Exception:  # Redis down: limit in memory for now
            ok, tokens = self.memory.take(key, rate, burst)
            backend = "memory (redis unavailable)"
        retry = 0.0 if ok else (1.0 - tokens) / rate if rate > 0 else 60.0
        return Decision(ok, scope, ident, per_min, burst, tokens, retry, backend)

    def check_principal(self, pr) -> list[Decision]:
        """User bucket, then tenant bucket; stops at the first that refuses."""
        out = []
        for scope, ident, per_min, burst in (
                ("user", f"{pr.tenant_id}:{pr.user_id}", settings.rate_user_per_min, settings.rate_user_burst),
                ("tenant", str(pr.tenant_id), settings.rate_tenant_per_min, settings.rate_tenant_burst)):
            d = self.check(scope, ident, per_min, burst)
            out.append(d)
            if not d.allowed:
                break
        return out

    def check_login(self, ip: str) -> Decision:
        return self.check("login", ip or "unknown", settings.rate_login_per_min, settings.rate_login_burst)


_LIMITER: RateLimiter | None = None


def limiter() -> RateLimiter:
    global _LIMITER
    if _LIMITER is None:
        _LIMITER = RateLimiter()
    return _LIMITER


def set_limiter(lim: RateLimiter | None):
    global _LIMITER
    _LIMITER = lim
