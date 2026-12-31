"""Answer and embedding cache: Redis when REDIS_URL is reachable, else in-process memory.

    answer cache      key = sha256 of (kind, tenant, role, clearance, readable topics, version scope,
                      as-of date, top_k, forced routes, index fingerprint, corpus date, answer model,
                      normalised question). The tenant, role and access fields are inside the key, so
                      one bank's or role's answer can never be served to another: a different
                      principal is simply a different key. Follow-up questions are keyed on the
                      question after memory rewrote it into a standalone one.
                      Stored only when the answer is not degraded (no fallback was used) and the
                      output guard didn't refuse it, so an outage never gets cached. TTL CACHE_TTL_S.
    embedding cache   key = sha256 of (embedder, index fingerprint, query text); value = the vector
                      (float32 bytes in Redis). A vector depends only on the text, so this one is
                      shared. TTL EMBED_CACHE_TTL_S.

The index fingerprint changes when ingestion runs, so a new index never serves old answers.
Redis calls go through the `redis` circuit breaker with a short timeout (REDIS_TIMEOUT_S): when
Redis is down the cache quietly uses memory and the trace says so (`cache.fallback`).
Every lookup is a traced stage (`cache.answer` / `cache.embedding`) with hit or miss.
Phase 6 hook: `stats()` counts hits and misses per kind for the metrics endpoint.
"""
from __future__ import annotations
import hashlib, json, re, threading, time
from collections import OrderedDict

from . import resilience
from .config import settings
from .tracing import stage

PREFIX = "rag:v5:"
_STATS = {"answer": {"hit": 0, "miss": 0, "store": 0, "skip": 0}, "embedding": {"hit": 0, "miss": 0, "store": 0, "skip": 0}}
_SLOCK = threading.Lock()


def _count(kind: str, what: str):
    with _SLOCK:
        _STATS[kind][what] += 1


def stats() -> dict:
    with _SLOCK:
        return json.loads(json.dumps(_STATS))


class MemoryCache:
    name = "memory"

    def __init__(self, max_items: int = 5000):
        self.max_items = max_items
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            v = self._d.get(key)
            if v is None:
                return None
            exp, val = v
            if exp < time.time():
                self._d.pop(key, None)
                return None
            self._d.move_to_end(key)
            return val

    def set(self, key: str, value, ttl: int):
        with self._lock:
            self._d[key] = (time.time() + ttl, value)
            self._d.move_to_end(key)
            while len(self._d) > self.max_items:
                self._d.popitem(last=False)

    def clear(self):
        with self._lock:
            self._d.clear()

    def size(self) -> int:
        return len(self._d)


class RedisCache:
    name = "redis"

    def __init__(self, url: str):
        import redis
        self.r = redis.Redis.from_url(url, socket_timeout=settings.redis_timeout_s,
                                      socket_connect_timeout=settings.redis_timeout_s)
        self.r.ping()

    def get(self, key: str):
        return resilience.call("redis", self.r.get, key, retries=0)

    def set(self, key: str, value, ttl: int):
        resilience.call("redis", self.r.set, key, value, ex=ttl, retries=0)

    def clear(self):
        for k in self.r.scan_iter(PREFIX + "*"):
            self.r.delete(k)

    def size(self) -> int:
        return sum(1 for _ in self.r.scan_iter(PREFIX + "*"))


_BACKEND = None
_MEMORY = MemoryCache(settings.cache_max_items)
_BLOCK = threading.Lock()


def backend():
    """Redis if REDIS_URL is set and answers a ping, else the memory cache."""
    global _BACKEND
    with _BLOCK:
        if _BACKEND is None:
            _BACKEND = _MEMORY
            if settings.redis_url:
                try:
                    _BACKEND = RedisCache(settings.redis_url)
                except Exception:
                    _BACKEND = _MEMORY
        return _BACKEND


def set_backend(b):
    """Tests: use this backend (None = choose again from REDIS_URL)."""
    global _BACKEND
    _BACKEND = b


def _get(key: str, kind: str):
    b = backend()
    try:
        return b.get(key), b.name
    except Exception as e:  # Redis down: memory for now
        with stage("cache.fallback") as s:
            s.status = "fallback"
            s.note(kind=kind, op="get", reason=f"{type(e).__name__}: {e}"[:200], using="memory")
        return _MEMORY.get(key), "memory"


def _set(key: str, value, ttl: int, kind: str):
    b = backend()
    try:
        b.set(key, value, ttl)
        return b.name
    except Exception as e:
        with stage("cache.fallback") as s:
            s.status = "fallback"
            s.note(kind=kind, op="set", reason=f"{type(e).__name__}: {e}"[:200], using="memory")
        _MEMORY.set(key, value, ttl)
        return "memory"


# ---------------------------------------------------------------- keys

def normalise(question: str) -> str:
    q = re.sub(r"\s+", " ", (question or "").lower()).strip()
    return re.sub(r"[\s?.!]+$", "", q)


def index_fingerprint() -> str:
    try:
        from .store import read_index_meta
        m = read_index_meta() or {}
    except Exception:
        m = {}
    reg = settings.registry_path
    mt = int(reg.stat().st_mtime) if reg.exists() else 0
    return hashlib.sha256(json.dumps([m.get("built_at"), m.get("chunks"), m.get("schema"), m.get("embed_backend"),
                                      mt], default=str).encode("utf-8")).hexdigest()[:16]


def answer_key(kind: str, question: str, principal, **scope) -> tuple[str, dict]:
    from .generation.factory import primary_generator
    g = primary_generator()
    parts = {
        "kind": kind, "tenant": str(principal.tenant_id), "role": principal.role, "clearance": principal.clearance,
        "topics": sorted(principal.topics), "system": principal.system,
        "index": index_fingerprint(), "corpus_date": settings.corpus_date,
        "model": f"{g.name}:{getattr(g, 'model', '')}", "question": normalise(question),
        **{k: (sorted(v) if isinstance(v, (list, set, tuple)) else v) for k, v in scope.items()},
    }
    raw = json.dumps(parts, sort_keys=True, default=str)
    return PREFIX + "answer:" + hashlib.sha256(raw.encode("utf-8")).hexdigest(), parts


# ---------------------------------------------------------------- answers

def get_answer(key: str, parts: dict | None = None) -> dict | None:
    if not settings.cache:
        return None
    with stage("cache.answer", input=key[-16:]) as s:
        raw, where = _get(key, "answer")
        val = None
        if raw is not None:
            try:
                val = json.loads(raw) if isinstance(raw, (bytes, str)) else raw
            except Exception:
                val = None
        hit = val is not None
        _count("answer", "hit" if hit else "miss")
        s.note(hit=hit, backend=where, tenant=(parts or {}).get("tenant"), role=(parts or {}).get("role"),
               age_s=round(time.time() - val["_stored_at"], 1) if hit and "_stored_at" in val else None)
        s.set_output("hit" if hit else "miss")
        return val


def put_answer(key: str, value: dict, reason_skip: str | None = None) -> str | None:
    """Store an answer unless reason_skip (degraded, refused...) says not to."""
    if not settings.cache:
        return None
    with stage("cache.answer.store", input=key[-16:]) as s:
        if reason_skip:
            _count("answer", "skip")
            s.status = "skipped"
            s.note(stored=False, reason=reason_skip)
            return None
        where = _set(key, json.dumps({**value, "_stored_at": time.time()}, default=str, ensure_ascii=False),
                     settings.cache_ttl_s, "answer")
        _count("answer", "store")
        s.note(stored=True, backend=where, ttl_s=settings.cache_ttl_s)
        return where


# ---------------------------------------------------------------- embeddings

class CachedEmbedder:
    """Wraps an embedder: embed_query goes through the cache, embed_documents doesn't."""

    def __init__(self, inner, ident: str):
        self.inner, self.ident = inner, ident
        for a in ("dim", "name", "model"):
            if hasattr(inner, a):
                setattr(self, a, getattr(inner, a))

    def embed_documents(self, texts):
        return self.inner.embed_documents(texts)

    def embed_query(self, text: str):
        if not settings.cache:
            return self.inner.embed_query(text)
        import numpy as np
        key = PREFIX + "emb:" + hashlib.sha256(f"{self.ident}\n{text}".encode("utf-8")).hexdigest()
        with stage("cache.embedding") as s:
            raw, where = _get(key, "embedding")
            if raw is not None:
                vec = np.frombuffer(raw, dtype=np.float32).tolist() if isinstance(raw, bytes) else list(raw)
                _count("embedding", "hit")
                s.note(hit=True, backend=where, dim=len(vec))
                return vec
            _count("embedding", "miss")
            vec = self.inner.embed_query(text)
            value = np.asarray(vec, dtype=np.float32).tobytes() if backend().name == "redis" else list(vec)
            where = _set(key, value, settings.embed_cache_ttl_s, "embedding")
            s.note(hit=False, backend=where, dim=len(vec))
            return vec

    def __getattr__(self, item):
        return getattr(self.inner, item)


def info() -> dict:
    b = backend()
    try:
        size = b.size()
    except Exception:
        size = None
    return {"enabled": settings.cache, "backend": b.name, "configured": "redis" if settings.redis_url else "memory",
            "ttl_s": settings.cache_ttl_s, "items": size, "stats": stats(),
            "breaker": resilience.states().get("redis")}
