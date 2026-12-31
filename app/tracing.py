"""Stage-level tracing for the RAG pipeline.

Every request gets a trace_id. Each pipeline stage (gateway, guardrails,
supervisor, retrieval, rerank, llm, output_guardrails...) is wrapped with
`stage(...)` or `@traced(...)`, which records status, latency, attempt number,
small input/output previews and the error if it failed. Phase 6: every finished span is
also handed to the observers registered with add_observer (Prometheus metrics, cost accounting). Spans are written as
JSON lines to data/traces.jsonl (RAG_TRACE_FILE), and also sent to Langfuse if LANGFUSE_* env vars
are set. Use show_trace.py to see which stage failed.
"""
from __future__ import annotations
import contextvars, functools, json, os, time, traceback, uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict

def _trace_file() -> str:
    # read lazily so a .env loaded after import still applies
    path = os.getenv("RAG_TRACE_FILE", "data/traces.jsonl")
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    return path

_trace_id = contextvars.ContextVar("trace_id", default=None)
_parent = contextvars.ContextVar("parent_span", default=None)
# who the trace runs for: every span of the trace carries these (phase 3)
_who = contextvars.ContextVar("who", default={"tenant_id": None, "role": None, "user_id": None})

try:  # optional export
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        from langfuse import Langfuse
        _lf = Langfuse()
    else:
        _lf = None
except Exception:
    _lf = None


from .safety.pii import mask as _mask_pii, mask_obj as _mask_obj

# phase 5: the gateway's request id, and its decision, for the trace that the endpoint starts
_request_id = contextvars.ContextVar("request_id", default=None)
_gateway = contextvars.ContextVar("gateway", default=None)


def set_request(request_id: str | None, gateway: dict | None = None):
    _request_id.set(request_id)
    _gateway.set(gateway)


def current_request_id() -> str | None:
    return _request_id.get()


def _preview(x, n=300):
    """Previews and errors are PII-masked before they are written (phase 5)."""
    try:
        s = x if isinstance(x, str) else json.dumps(x, default=str, ensure_ascii=False)
    except Exception:
        s = repr(x)
    return _mask_pii(s[: n * 2])[:n]


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_id: str | None
    stage: str
    tenant_id: str | None = None
    role: str | None = None
    user_id: str | None = None
    attempt: int = 1
    status: str = "running"  # ok | error | skipped | fallback
    start: float = field(default_factory=time.time)
    latency_ms: float | None = None
    input: str | None = None
    output: str | None = None
    error: str | None = None
    meta: dict = field(default_factory=dict)

    def set_output(self, value):
        self.output = _preview(value)

    def note(self, **kw):  # e.g. span.note(chunks=8, model="groq", tokens=512)
        self.meta.update(kw)


def start_trace(tenant_id: str | None = None, user_id: str | None = None, role: str | None = None,
                **meta) -> str:
    tid = uuid.uuid4().hex[:16]
    _trace_id.set(tid)
    _parent.set(None)
    _who.set({"tenant_id": tenant_id, "role": role, "user_id": user_id})
    rid = _request_id.get()
    _write({"trace_id": tid, "type": "trace", "tenant_id": tenant_id, "role": role,
            "user_id": user_id, "start": time.time(), "request_id": rid, **meta})
    gw = _gateway.get()
    if gw:  # what the gateway decided for this request (it ran before the trace existed)
        _write({"trace_id": tid, "type": "span", "span_id": uuid.uuid4().hex[:8], "parent_id": None,
                "stage": "gateway", "tenant_id": tenant_id, "role": role, "user_id": user_id, "attempt": 1,
                "status": "ok", "start": gw.get("start", time.time()), "latency_ms": gw.get("latency_ms"),
                "input": gw.get("path"), "output": None, "error": None, "meta": gw})
    return tid


def snapshot() -> dict:
    """The tracing context (trace id, parent span, identity), to carry into another thread."""
    return {"trace_id": _trace_id.get(), "parent": _parent.get(), "who": dict(_who.get())}


def restore(snap: dict | None):
    """Re-enter a context taken with snapshot() (e.g. inside a LangGraph node run on a worker thread)."""
    if not snap:
        return
    _trace_id.set(snap.get("trace_id"))
    _parent.set(snap.get("parent"))
    _who.set(snap.get("who") or {"tenant_id": None, "role": None, "user_id": None})


def current_identity() -> dict:
    return dict(_who.get())


_WLOCK = __import__("threading").Lock()
# phase 6: functions called with every finished span record (metrics, cost accounting). An observer
# that raises is ignored, so monitoring can never break a request.
_OBSERVERS: list = []


def add_observer(fn):
    if fn not in _OBSERVERS:
        _OBSERVERS.append(fn)


def remove_observer(fn):
    if fn in _OBSERVERS:
        _OBSERVERS.remove(fn)


def _notify(rec: dict):
    for fn in list(_OBSERVERS):
        try:
            fn(rec)
        except Exception:
            pass


def _write(rec: dict):
    line = json.dumps(rec, default=str, ensure_ascii=False) + "\n"
    with _WLOCK, open(_trace_file(), "a", encoding="utf-8") as f:
        f.write(line)


def current_trace_id() -> str | None:
    return _trace_id.get()


def load_trace(trace_id: str) -> list[dict]:
    """All records (trace header + spans) for one trace, in start order."""
    out = []
    try:
        with open(_trace_file(), encoding="utf-8") as f:
            for line in f:
                if trace_id in line:
                    rec = json.loads(line)
                    if rec.get("trace_id") == trace_id:
                        out.append(rec)
    except FileNotFoundError:
        pass
    return sorted(out, key=lambda r: r.get("start", 0))


@contextmanager
def stage(name: str, input=None, tenant_id=None, attempt=1, **meta):
    tid = _trace_id.get() or start_trace(tenant_id)
    who = _who.get()
    span = Span(tid, uuid.uuid4().hex[:8], _parent.get(), name, tenant_id or who["tenant_id"],
                who["role"], who["user_id"], attempt,
                input=_preview(input) if input is not None else None, meta=meta)
    token = _parent.set(span.span_id)
    t0 = time.perf_counter()
    try:
        yield span
        if span.status == "running":
            span.status = "ok"
    except Exception as e:
        span.status = "error"
        span.error = _mask_pii(f"{type(e).__name__}: {e}\n" + traceback.format_exc(limit=3))
        raise
    finally:
        span.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        _parent.reset(token)
        rec = asdict(span); rec["type"] = "span"
        if rec["meta"]:
            rec["meta"] = _mask_obj(rec["meta"])
        _write(rec)
        _notify(rec)
        if _lf:
            try:
                _lf.span(trace_id=tid, name=name, input=span.input, output=span.output,
                         metadata={**span.meta, "status": span.status, "error": span.error,
                                   "tenant_id": span.tenant_id, "role": span.role})
            except Exception:
                pass


def traced(name: str):
    """Decorator version: @traced("retrieval")"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            with stage(name, input={"args": a[1:] if a else a, "kwargs": kw}) as s:
                out = fn(*a, **kw)
                s.set_output(out)
                return out
        return wrapper
    return deco
