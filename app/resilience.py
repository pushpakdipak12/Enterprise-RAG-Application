"""Timeouts, retries with backoff, and circuit breakers for every outside dependency.

    resilience.call("qdrant", fn, *args)        # breaker check -> try -> retry transient errors -> result

One `CircuitBreaker` per dependency: `groq`, `gemini` (LLM providers), `qdrant`, `postgres`,
`graph` (Neo4j) and `redis`. A breaker is

    closed     calls go through; BREAKER_FAILURES failures in a row open it
    open       calls fail at once with BreakerOpen (no waiting on a dead service) for BREAKER_RESET_S
    half_open  after the cool-down one trial call goes through: success closes it, failure opens it again

Retries: only transient errors (timeouts, connection errors, HTTP 408/425/429/5xx) are retried,
up to `retries` extra times, sleeping RETRY_BASE_S * 2^n (capped at RETRY_MAX_S, with jitter,
honouring a Retry-After the server sent). A 400/401/403/404 is not retried but still counts as a
failure, so a wrong API key opens the breaker and later calls go straight to the fallback.

Timeouts are set where the call is made (they need the client's own setting): LLM_TIMEOUT_S on
the Groq and Gemini clients, QDRANT_TIMEOUT_S on the Qdrant client, connect_timeout and
statement_timeout on Postgres, connection_timeout on Neo4j, REDIS_TIMEOUT_S on Redis.

Tracing: a first try that succeeds adds nothing to the trace. Every failed try (`dep.<name>`,
status error, with the attempt number and the error), every retry, every breaker state change
(`breaker.<name>`, with from/to and the reason) and every call refused by an open breaker
(`breaker.<name>.rejected`, status skipped) is a traced stage.
"""
from __future__ import annotations
import random, threading, time
from dataclasses import dataclass, field

from .config import settings
from .tracing import stage


class BreakerOpen(RuntimeError):
    def __init__(self, name: str, retry_in: float):
        super().__init__(f"{name} is unavailable (circuit open, next try in {retry_in:.0f}s)")
        self.name, self.retry_in = name, retry_in


class DependencyError(RuntimeError):
    """The dependency failed after its retries (the original error is __cause__)."""
    def __init__(self, name: str, error: Exception, attempts: int):
        super().__init__(f"{name} failed after {attempts} attempt(s): {type(error).__name__}: {error}"[:400])
        self.name, self.error, self.attempts = name, error, attempts


TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}
_TRANSIENT_NAMES = ("timeout", "timedout", "connection", "connecterror", "ratelimit", "serviceunavailable",
                    "internalserver", "apiconnection", "readerror", "remoteprotocol", "operationalerror",
                    "responsehandling", "unavailable", "busyloading")


def status_of(e: Exception) -> int | None:
    for attr in ("status_code", "code", "status"):
        v = getattr(e, attr, None)
        if isinstance(v, int):
            return v
    resp = getattr(e, "response", None)
    v = getattr(resp, "status_code", None)
    return v if isinstance(v, int) else None


def is_transient(e: Exception) -> bool:
    st = status_of(e)
    if st is not None:
        return st in TRANSIENT_STATUS
    if isinstance(e, (TimeoutError, ConnectionError)):
        return True
    names = "".join(c.__name__.lower() for c in type(e).__mro__)
    return any(n in names for n in _TRANSIENT_NAMES)


def retry_after(e: Exception) -> float | None:
    resp = getattr(e, "response", None)
    h = getattr(resp, "headers", None)
    try:
        v = h.get("retry-after") if h is not None else None
        return float(v) if v is not None else None
    except Exception:
        return None


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 5
    reset_s: float = 30.0
    clock: callable = time.monotonic
    state: str = "closed"
    failures: int = 0
    opened_at: float = 0.0
    last_error: str | None = None
    trips: int = 0
    history: list = field(default_factory=list)   # last state changes, for /api/health and tests
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _trial: bool = False

    def _move(self, to: str, reason: str):
        frm, self.state = self.state, to
        if to == "open":
            self.opened_at = self.clock()
            self.trips += 1
        self.history = (self.history + [{"at": time.time(), "from": frm, "to": to, "reason": reason[:200]}])[-20:]
        with stage(f"breaker.{self.name}", input=reason[:200]) as s:
            s.note(**{"from": frm, "to": to, "failures": self.failures, "reason": reason[:200],
                      "reset_s": self.reset_s})
            if to == "open":
                s.status = "error"

    def retry_in(self) -> float:
        return max(0.0, self.reset_s - (self.clock() - self.opened_at)) if self.state == "open" else 0.0

    def allow(self) -> bool:
        with self._lock:
            if self.state == "closed":
                return True
            if self.state == "open":
                if self.clock() - self.opened_at >= self.reset_s:
                    self._move("half_open", f"cool-down of {self.reset_s:.0f}s over: one trial call")
                    self._trial = True
                    return True
                return False
            # half open: only the one trial call
            if not self._trial:
                self._trial = True
                return True
            return False

    def success(self):
        with self._lock:
            if self.state == "half_open":
                self.failures = 0
                self._trial = False
                self._move("closed", "trial call succeeded")
            else:
                self.failures = 0

    def failure(self, err: Exception | str):
        msg = err if isinstance(err, str) else f"{type(err).__name__}: {err}"
        with self._lock:
            self.failures += 1
            self.last_error = msg[:300]
            if self.state == "half_open":
                self._trial = False
                self._move("open", f"trial call failed: {msg}")
            elif self.state == "closed" and self.failures >= self.failure_threshold:
                self._move("open", f"{self.failures} failures in a row; last: {msg}")

    def public(self) -> dict:
        return {"state": self.state, "failures": self.failures, "trips": self.trips,
                "retry_in_s": round(self.retry_in(), 1), "last_error": self.last_error}


_BREAKERS: dict[str, CircuitBreaker] = {}
_LOCK = threading.Lock()


def breaker(name: str) -> CircuitBreaker:
    with _LOCK:
        if name not in _BREAKERS:
            _BREAKERS[name] = CircuitBreaker(name, settings.breaker_failures, settings.breaker_reset_s)
        return _BREAKERS[name]


def reset(name: str | None = None, **overrides):
    """Tests and admin: forget breaker state (optionally with other thresholds or a fake clock)."""
    with _LOCK:
        for n in ([name] if name else list(_BREAKERS)):
            _BREAKERS.pop(n, None)
        if name and overrides:
            _BREAKERS[name] = CircuitBreaker(name, overrides.pop("failure_threshold", settings.breaker_failures),
                                             overrides.pop("reset_s", settings.breaker_reset_s), **overrides)


def states() -> dict:
    return {n: b.public() for n, b in sorted(_BREAKERS.items())}


_sleep = time.sleep  # tests replace it


def backoff(attempt: int, err: Exception | None = None) -> float:
    ra = retry_after(err) if err is not None else None
    if ra is not None:
        return min(ra, settings.retry_max_s)
    d = min(settings.retry_base_s * (2 ** (attempt - 1)), settings.retry_max_s)
    return d * (0.75 + random.random() * 0.5)


def call(name: str, fn, *args, retries: int | None = None, retry_on=is_transient, counts=None, **kwargs):
    """Run fn(*args, **kwargs) behind the `name` breaker, retrying transient errors.
    counts(e) says whether an error is the dependency's fault (default: every error); a bad SQL
    query, for example, is the caller's fault and must not open the database breaker."""
    br = breaker(name)
    retries = settings.dep_retries if retries is None else retries
    if not br.allow():
        with stage(f"breaker.{name}.rejected") as s:
            s.status = "skipped"
            s.note(state=br.state, retry_in_s=round(br.retry_in(), 1), reason="circuit open: call not attempted")
        raise BreakerOpen(name, br.retry_in())
    attempt = 0
    while True:
        attempt += 1
        try:
            if attempt == 1:
                out = fn(*args, **kwargs)
            else:
                with stage(f"dep.{name}", attempt=attempt) as s:
                    s.note(retry=True)
                    out = fn(*args, **kwargs)
            br.success()
            return out
        except BreakerOpen:
            raise
        except Exception as e:
            transient = retry_on(e)
            if counts is not None and not counts(e):
                br.success()  # it answered: the service itself is fine
                raise
            with stage(f"dep.{name}.failed", attempt=attempt) as s:
                s.status = "error"
                s.error = f"{type(e).__name__}: {e}"[:400]
                s.note(transient=transient, will_retry=transient and attempt <= retries)
            br.failure(e)
            if not transient or attempt > retries or br.state == "open":
                raise DependencyError(name, e, attempt) from e
            wait = backoff(attempt, e)
            with stage(f"dep.{name}.backoff", attempt=attempt) as s:
                s.note(sleep_s=round(wait, 2), reason=f"transient {type(e).__name__}")
            _sleep(wait)
