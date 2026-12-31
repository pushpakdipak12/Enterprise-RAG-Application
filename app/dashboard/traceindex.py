"""A per-trace summary index over the trace file (RAG_TRACE_FILE, default data/traces.jsonl).

The trace file is append-only JSON lines (app/tracing.py). This module reads it incrementally: each
refresh() reads only the bytes added since the last one (and starts over if the file was replaced or
cut), and folds every record into one small summary per trace:

    trace_id, tenant_id, user_id, role, kind (ask | agent | gateway | ...), start, request_id,
    conversation_id, root stage, question preview (already PII-masked by the tracer), latency,
    status (ok | degraded | error | blocked), span and error counts, the first error, cache hit,
    CRAG attempts and rewrites, LLM calls per provider and model with tokens, model fallbacks,
    breaker trips and rejections, dependency failures and timeouts, the gateway's HTTP status.

The dashboard's statistics (stats.py) and the Traces tab are computed from these summaries. Every
reader filters on tenant_id, which comes from the trace header the API wrote for the verified user.
At most DASHBOARD_MAX_TRACES summaries are kept in memory (oldest dropped first).
"""
from __future__ import annotations
import json, os, threading
from collections import OrderedDict

from ..config import settings

ROOTS = ("request", "agent")          # the endpoint-level span of /api/ask and /api/chat
USER_KINDS = ("ask", "agent")


def trace_file() -> str:
    return os.getenv("RAG_TRACE_FILE", str(settings.data_dir / "traces.jsonl"))


def _new(tid: str) -> dict:
    return {"trace_id": tid, "tenant_id": None, "user_id": None, "role": None, "kind": None, "start": None,
            "request_id": None, "conversation_id": None, "root": None, "question": None, "latency_ms": None,
            "root_status": None, "status": "ok", "spans": 0, "errors": 0, "first_error": None,
            "error_stages": [], "knows": None, "blocked": False, "block_reason": None, "cache_hit": None,
            "attempts": None, "rewrites": 0, "degraded": False, "llm": {}, "fallbacks": [],
            "breaker_trips": [], "breaker_rejects": {}, "dep_failures": {}, "timeouts": 0, "http_status": None,
            "top_level_ms": 0.0, "routes": None,
            # evaluation tab: output guard, embedding cache, who wrote the answer, router, retrieval
            "grounded_share": None, "guard_action": None, "unsupported": 0, "embed_hits": 0, "embed_lookups": 0,
            "cache_backend": None, "generator": None, "synth_method": None, "answer_llm": None,
            "router_source": None, "top_rerank": None}


def _dep(stage: str) -> str:
    # dep.groq.failed -> groq ; breaker.qdrant.rejected -> qdrant
    parts = stage.split(".")
    return parts[1] if len(parts) > 1 else "?"


class TraceIndex:
    def __init__(self, max_traces: int | None = None):
        self.max = max_traces or settings.dashboard_max_traces
        self._lock = threading.RLock()
        self._t: "OrderedDict[str, dict]" = OrderedDict()
        self._path: str | None = None
        self._off = 0
        self._ino = None

    # ------------------------------------------------------------ reading
    def reset(self):
        with self._lock:
            self._t.clear()
            self._off, self._ino, self._path = 0, None, None

    def refresh(self) -> int:
        """Read what was appended since the last call. Returns the number of new records."""
        path = trace_file()
        with self._lock:
            try:
                st = os.stat(path)
            except FileNotFoundError:
                if self._path == path:
                    self.reset()
                return 0
            ino = (st.st_dev, st.st_ino)
            if path != self._path or ino != self._ino or st.st_size < self._off:
                self._t.clear()
                self._off, self._path, self._ino = 0, path, ino
            if st.st_size == self._off:
                return 0
            n = 0
            with open(path, "rb") as f:
                f.seek(self._off)
                while True:
                    line = f.readline()
                    if not line or not line.endswith(b"\n"):
                        break  # a line still being written: read it next time
                    self._off += len(line)
                    try:
                        rec = json.loads(line.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if isinstance(rec, dict) and rec.get("trace_id"):
                        self._add(rec)
                        n += 1
            while len(self._t) > self.max:
                self._t.popitem(last=False)
            return n

    def _add(self, r: dict):
        tid = r["trace_id"]
        s = self._t.get(tid)
        if s is None:
            s = self._t[tid] = _new(tid)
        if r.get("type") == "trace":
            for k in ("tenant_id", "user_id", "role", "kind", "start", "request_id", "conversation_id"):
                if r.get(k) is not None:
                    s[k] = str(r[k]) if k in ("tenant_id", "user_id") else r[k]
            return
        stage, status, meta = r.get("stage") or "", r.get("status") or "ok", r.get("meta") or {}
        s["spans"] += 1
        if s["tenant_id"] is None and r.get("tenant_id") is not None:
            s["tenant_id"] = str(r["tenant_id"])
        if s["user_id"] is None and r.get("user_id") is not None:
            s["user_id"] = str(r["user_id"])
        if s["role"] is None and r.get("role"):
            s["role"] = r["role"]
        if s["start"] is None or (r.get("start") and r["start"] < s["start"]):
            s["start"] = r.get("start") or s["start"]
        top = r.get("parent_id") is None
        if top and stage != "gateway":
            s["top_level_ms"] += float(r.get("latency_ms") or 0)
            if s["question"] is None and stage.startswith("guardrails.input") and r.get("input"):
                s["question"] = r["input"]
        if stage in ROOTS:
            s["root"], s["root_status"] = stage, status
            s["latency_ms"] = r.get("latency_ms")
            if r.get("input"):
                s["question"] = r["input"]
            if "knows" in meta:
                s["knows"] = bool(meta.get("knows"))
            if meta.get("attempts") is not None:
                s["attempts"] = meta.get("attempts")
            if meta.get("cache_hit") is not None:
                s["cache_hit"] = bool(meta.get("cache_hit"))
            if meta.get("degraded"):
                s["degraded"] = True
            if meta.get("routes") is not None:
                s["routes"] = meta.get("routes")
        if status == "error":
            s["errors"] += 1
            if stage not in s["error_stages"]:
                s["error_stages"].append(stage)
            if s["first_error"] is None:
                s["first_error"] = {"stage": stage, "error": (r.get("error") or "").split("\n")[0][:300]}
        if status == "blocked":
            s["blocked"] = True
            s["block_reason"] = meta.get("reason") or meta.get("decision") or stage
        if stage == "gateway":
            if meta.get("status") is not None:
                s["http_status"] = meta.get("status")
            if status == "blocked" and s["kind"] is None:
                s["kind"] = "gateway"
        elif stage == "cache.answer" and "hit" in meta:
            s["cache_hit"] = bool(meta.get("hit")) or bool(s["cache_hit"])
            s["cache_backend"] = meta.get("backend") or s["cache_backend"]
        elif stage == "cache.embedding" and "hit" in meta:
            s["embed_lookups"] += 1
            s["embed_hits"] += bool(meta.get("hit"))
            s["cache_backend"] = s["cache_backend"] or meta.get("backend")
        elif stage == "guardrails.output":
            if meta.get("action") is not None:
                s["guard_action"] = meta.get("action")
            if meta.get("grounded_share") is not None:
                s["grounded_share"] = float(meta["grounded_share"])
            s["unsupported"] = len(meta.get("unsupported") or [])
        elif stage == "agent.documents.generate" and meta.get("generator"):
            s["generator"] = str(meta["generator"])
        elif stage.startswith("generate.") and stage != "generate":
            s["generator"] = str(meta.get("provider") or stage.split(".", 1)[1])
        elif stage == "agent.synthesize" and meta.get("method"):
            s["synth_method"] = meta["method"]
        elif stage == "agent.route" and meta.get("source"):
            s["router_source"] = meta["source"]
        elif stage == "agent.documents.retrieve" and meta.get("top_rerank") is not None:
            if s["top_rerank"] is None:
                s["top_rerank"] = meta["top_rerank"]
        elif stage == "agent.documents.rewrite":
            s["rewrites"] += 1
        elif stage == "llm.fallback":
            s["fallbacks"].append({"from": meta.get("from"), "to": meta.get("to"), "reason": meta.get("reason")})
        elif stage.startswith("llm."):   # one span per model call (phase 5+: llm.groq, llm.gemini, llm.extractive)
            prov = stage.split(".", 1)[1]
            model = str(meta.get("model") or "")
            key = f"{prov}|{model}"
            m = s["llm"].setdefault(key, {"provider": prov, "model": model, "calls": 0, "errors": 0,
                                          "tokens_in": 0, "tokens_out": 0, "latency_ms": 0.0})
            m["calls"] += 1
            m["errors"] += int(status == "error")
            m["tokens_in"] += int(meta.get("tokens_in") or 0)
            m["tokens_out"] += int(meta.get("tokens_out") or 0)
            m["latency_ms"] += float(r.get("latency_ms") or 0)
            if status == "ok" and meta.get("purpose") in ("answer", "synthesis") and prov != "extractive":
                s["answer_llm"] = prov
            elif status == "ok" and "purpose" not in meta and s["generator"] is None:
                s["generator"] = prov   # phase 1-4 traces: the generator's own llm.<backend> span
        elif stage.startswith("breaker."):
            dep = _dep(stage)
            if stage.endswith(".rejected"):
                s["breaker_rejects"][dep] = s["breaker_rejects"].get(dep, 0) + 1
            elif meta.get("to"):
                s["breaker_trips"].append({"dependency": dep, "from": meta.get("from"), "to": meta.get("to")})
        elif stage.startswith("dep.") and stage.endswith(".failed"):
            dep = _dep(stage)
            s["dep_failures"][dep] = s["dep_failures"].get(dep, 0) + 1
            if "timeout" in (r.get("error") or "").lower() or "timed out" in (r.get("error") or "").lower():
                s["timeouts"] += 1
        if status in ("fallback",) and stage.startswith("agent.documents"):
            s["degraded"] = True
        s["status"] = _status(s)

    # ------------------------------------------------------------ reading out
    def for_tenant(self, tenant_id: str, since: float | None = None, kinds=None) -> list[dict]:
        self.refresh()
        tid = str(tenant_id)
        with self._lock:
            out = [s for s in self._t.values() if s["tenant_id"] == tid
                   and (since is None or (s["start"] or 0) >= since)
                   and (kinds is None or s["kind"] in kinds)]
        return out

    def get(self, trace_id: str) -> dict | None:
        self.refresh()
        with self._lock:
            return self._t.get(trace_id)

    def size(self) -> int:
        with self._lock:
            return len(self._t)


def _status(s: dict) -> str:
    if s["blocked"] and s["root_status"] != "error":
        return "blocked"
    if s["root_status"] == "error" or (s["root_status"] is None and s["errors"] and s["kind"] in USER_KINDS):
        return "error"
    if s["errors"] or s["degraded"] or s["fallbacks"]:
        return "degraded"  # something failed inside, the answer still came back
    return "ok"


def answered_by(s: dict) -> str:
    """Who wrote the answer a user got: cache, a real model (groq, gemini), extractive (the no-LLM
    backup) or composed (graph and SQL facts put together without a model)."""
    if s.get("cache_hit"):
        return "cache"
    if s.get("synth_method") == "llm" and s.get("answer_llm"):
        return s["answer_llm"]
    g = s.get("generator")
    if g and g != "none":
        return "extractive" if g in ("extractive", "fallback") else g
    if s.get("synth_method") == "compose":
        return "composed"
    if s.get("answer_llm"):
        return s["answer_llm"]
    return "none"


NO_LLM = {"extractive", "composed", "none", "cache"}


def latency(s: dict) -> float | None:
    if s.get("latency_ms") is not None:
        return float(s["latency_ms"])
    return float(s["top_level_ms"]) if s.get("top_level_ms") else None


_INDEX: TraceIndex | None = None
_ILOCK = threading.Lock()


def index() -> TraceIndex:
    global _INDEX
    with _ILOCK:
        if _INDEX is None:
            _INDEX = TraceIndex()
        return _INDEX
