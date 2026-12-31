"""Model router: one place for every LLM call.

    models().chat(system, user, max_tokens=400, json_mode=False, purpose="answer")

- purpose picks the model: "answer" and "synthesis" use the main model (GROQ_MODEL / GEMINI_MODEL);
  "route", "grade", "rewrite", "followup" and "sql" use the fast one (GROQ_FAST_MODEL /
  GEMINI_FAST_MODEL; empty = the main model).
- The prompt is PII-masked here, so no caller can send a PAN or phone number to a provider.
- Providers are tried in MODEL_ORDER. Each one runs behind its circuit breaker with LLM_RETRIES
  retries on transient errors (timeouts, 429, 5xx) and exponential backoff. An open breaker skips
  the provider at once. If every provider fails, AllModelsFailed is raised and the caller uses its
  own offline fallback (the extractive answer, the rule router, the lexical grader).
- Every provider try is a traced stage `llm.<provider>` (status ok, error or skipped, with
  tokens_in / tokens_out; phase 6 estimates them when a provider sends none), and a
  switch to the next provider is a stage `llm.fallback` with the reason.
- `with recording() as calls:` collects one record per provider try inside the block (purpose,
  provider, model, ok, error, HTTP status, whether it was a rate limit and of which kind). The answer
  eval uses it to tell a real model answer from a fallback, and to wait or stop on Groq's limits.
"""
from __future__ import annotations
import contextlib, contextvars, re, threading
from dataclasses import dataclass, field

from .. import resilience
from ..config import settings
from ..safety import pii
from ..tracing import stage
from .providers import Provider, configured

FAST_PURPOSES = {"route", "grade", "rewrite", "followup", "sql"}


_CALLS: contextvars.ContextVar[list | None] = contextvars.ContextVar("llm_calls", default=None)
_RX_WAIT = re.compile(r"try again in\s*(?:(\d+)h)?\s*(?:(\d+)m(?!s))?\s*(?:([\d.]+)s)?", re.I)
_RX_DAY = re.compile(r"per day|\b(?:TPD|RPD)\b|daily", re.I)
_RX_MIN = re.compile(r"per minute|\b(?:TPM|RPM)\b", re.I)


def rate_limit_info(e: BaseException) -> dict | None:
    """{"kind": "day" | "minute" | "unknown", "wait_s": float | None} when e (or its cause) is a
    rate-limit error (HTTP 429 or a RateLimit/ResourceExhausted error class), else None."""
    seen = 0
    while e is not None and seen < 4:
        names = "".join(c.__name__.lower() for c in type(e).__mro__)
        if resilience.status_of(e) == 429 or "ratelimit" in names or "resourceexhausted" in names:
            msg = str(e)
            wait = resilience.retry_after(e)
            m = _RX_WAIT.search(msg)
            if wait is None and m and any(m.groups()):
                h, mi, sec = m.groups()
                wait = int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0)
            kind = "day" if _RX_DAY.search(msg) else "minute" if _RX_MIN.search(msg) else "unknown"
            return {"kind": kind, "wait_s": wait, "message": msg[:300]}
        e, seen = (e.__cause__ or e.__context__), seen + 1
    return None


def _retry_llm(e: Exception) -> bool:
    """Retry transient errors, but not a daily quota: waiting seconds won't bring it back."""
    if not resilience.is_transient(e):
        return False
    rl = rate_limit_info(e)
    return not (rl and rl["kind"] == "day")


@contextlib.contextmanager
def recording():
    """Collect a record of every provider try made inside the block (see the module docstring)."""
    calls: list = []
    token = _CALLS.set(calls)
    try:
        yield calls
    finally:
        _CALLS.reset(token)


def _record(**kw):
    calls = _CALLS.get()
    if calls is not None:
        calls.append(kw)


class AllModelsFailed(RuntimeError):
    def __init__(self, errors: list[tuple[str, str]]):
        super().__init__("every model failed: " + "; ".join(f"{p}: {e}" for p, e in errors)[:500])
        self.errors = errors


@dataclass
class ChatResult:
    text: str
    provider: str
    model: str
    usage: dict = field(default_factory=dict)
    fallbacks: list = field(default_factory=list)   # [(provider, reason)] tried before this one


class ModelRouter:
    def __init__(self, providers: list[Provider]):
        self.providers = providers

    def __bool__(self):
        return bool(self.providers)

    @property
    def primary(self) -> Provider | None:
        return self.providers[0] if self.providers else None

    def chat(self, system: str, user: str, max_tokens: int = 400, json_mode: bool = False,
             purpose: str = "answer") -> ChatResult:
        system, user = pii.mask(system), pii.mask(user)
        errors: list[tuple[str, str]] = []
        for i, p in enumerate(self.providers):
            model = p.fast_model if purpose in FAST_PURPOSES else p.model
            with stage(f"llm.{p.name}", input=user[-300:]) as s:
                s.note(provider=p.name, model=model, purpose=purpose, order=i + 1)
                try:
                    out = resilience.call(p.name, p.chat, system, user, max_tokens, json_mode, model,
                                          retries=settings.llm_retries, retry_on=_retry_llm)
                except resilience.BreakerOpen as e:
                    s.status = "skipped"; s.note(reason=str(e))
                    errors.append((p.name, str(e)))
                    _record(purpose=purpose, provider=p.name, model=model, ok=False, error="breaker_open",
                            rate_limit=None)
                except Exception as e:
                    s.status = "error"; s.note(reason=f"{type(e).__name__}: {e}"[:300])
                    errors.append((p.name, f"{type(e).__name__}: {e}"[:200]))
                    rl = rate_limit_info(e)
                    _record(purpose=purpose, provider=p.name, model=model, ok=False,
                            error=f"{type(e.__cause__ or e).__name__}: {e.__cause__ or e}"[:300], rate_limit=rl)
                else:
                    if not out.text:
                        why = "empty reply" + (" (finish_reason=length: max_tokens used up, e.g. by reasoning)"
                                               if (out.usage or {}).get("finish_reason") == "length" else "")
                        s.status = "error"; s.note(reason=why)
                        resilience.breaker(p.name).failure(why)
                        errors.append((p.name, why))
                        _record(purpose=purpose, provider=p.name, model=model, ok=False, error=why, rate_limit=None)
                    else:
                        usage = dict(out.usage or {})
                        if usage.get("tokens_in") is None or usage.get("tokens_out") is None:
                            # phase 6: the provider sent no counts; estimate (about 4 characters a token)
                            # so the cost ledger is not silently zero, and say it is an estimate
                            if usage.get("tokens_in") is None:
                                usage["tokens_in"] = max(1, (len(system) + len(user)) // 4)
                            if usage.get("tokens_out") is None:
                                usage["tokens_out"] = max(1, len(out.text) // 4)
                            usage["tokens_estimated"] = True
                        s.note(**{k: v for k, v in usage.items() if v is not None})
                        s.set_output(out.text)
                        _record(purpose=purpose, provider=p.name, model=model, ok=True, error=None, rate_limit=None,
                                tokens_in=usage.get("tokens_in"), tokens_out=usage.get("tokens_out"))
                        return ChatResult(out.text, p.name, model, usage, list(errors))
            if i + 1 < len(self.providers):
                with stage("llm.fallback") as s:
                    s.status = "fallback"
                    s.note(**{"from": p.name, "to": self.providers[i + 1].name, "reason": errors[-1][1]})
        raise AllModelsFailed(errors or [("none", "no model configured")])


_ROUTER: ModelRouter | None = None
_LOCK = threading.Lock()


def models() -> ModelRouter:
    global _ROUTER
    with _LOCK:
        if _ROUTER is None:
            _ROUTER = ModelRouter(configured())
        return _ROUTER


def set_models(router: ModelRouter | None):
    """Tests: use these providers (None = build again from the settings)."""
    global _ROUTER
    _ROUTER = router
