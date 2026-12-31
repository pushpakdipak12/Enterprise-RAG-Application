"""Phase 2 retrieval: exact-ID lookup + dense + BM25, reciprocal rank fusion, rerank.

    question
      ├─ exact_id   reference numbers in the question -> that document's chunks (pinned first)
      ├─ dense      embedder vector, Qdrant HNSW          ┐
      ├─ sparse     BM25 sparse vector, Qdrant IDF         ├─ reciprocal rank fusion
      └─ (exact-ID chunks join the candidate list)        ┘
    -> rerank top N (cross-encoder, or lexical offline) + soft in-force prior
    -> relevance gate (unknown reference / low rerank score) -> top k

Every step is a tracing stage. RETRIEVAL_MODE=dense gives phase 1 behaviour on the same index.

Phase 3: every retrieval runs for a Principal (tenant, role, clearance, readable topics) and a
VersionSpec (current / as_of / all). security.policy.scope_filter turns them into one Qdrant
filter that goes into EVERY query below (dense, BM25, the exact-ID lookup and the title-page
scroll), so nothing the user may not read is ever a candidate. No filtering after ranking.
Without a principal (offline scripts, phase 1/2 tests) the system principal is used: the
shared RBI corpus only, never a tenant's private documents.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from functools import lru_cache

from ..config import settings
from ..embeddings import load_embedder, BM25SparseEncoder
from ..tracing import stage
from .. import store
from ..security.policy import (NoAccess, OLD_STATUSES, VersionSpec, can_read, resolve_version,
                               scope_filter, status_at)
from ..security.principal import Principal
from . import ids as idlookup
from .rerank import build_reranker

# cosine score below which nothing counts as relevant (dense-only mode)
DEFAULT_MIN_SCORE = {"hash": 0.12, "fastembed": 0.60}

# status prior: added to the rerank score unless the question is about the past
STATUS_WEIGHT = {"in_force": 1.0, "current": 0.7,  # current = FAQ in force: restates, binds less
                 "issued_not_yet_effective": 0.5,
                 "press_release": 0.0, "draft_not_in_force": 0.0, "superseded": -1.0, "withdrawn": -1.0}
_HISTORY = re.compile(r"\b(original|originally|earlier|previous|previously|old|older|was|were|"
                      r"used to|history|historical|repealed|superseded|withdrawn|"
                      r"20(?:1\d|2[0-3]))\b", re.I)


@dataclass
class Hit:
    score: float
    payload: dict
    scores: dict = field(default_factory=dict)  # per-stage scores and ranks, for traces and the eval
    status: str | None = None                   # status on the request's as-of date

    @property
    def doc_id(self) -> str:
        return self.payload["doc_id"]


@dataclass
class Retrieval:
    hits: list[Hit]                       # final ranking, top_k
    refused: bool = False
    reason: str | None = None             # why nothing counts as relevant
    known_ids: list = field(default_factory=list)    # [(raw, [doc_ids])]
    unknown_ids: list = field(default_factory=list)  # [(raw, [doc_ids mentioning it])]
    mode: str = "hybrid"
    reranker: str = ""
    version: VersionSpec = field(default_factory=VersionSpec)
    forbidden_ids: list = field(default_factory=list)   # [(raw, [doc_ids])] named but not readable
    superseded_ids: list = field(default_factory=list)  # [(raw, doc_id, replaced by, on)] old, excluded

    def __iter__(self):  # so `for h in retrieve(...)` keeps working
        return iter(self.hits)

    def __len__(self):
        return len(self.hits)

    def __getitem__(self, i):
        return self.hits[i]


class IndexMissing(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _components():
    meta = store.read_index_meta()
    if not meta:
        raise IndexMissing("No index yet. Run: python -m app.ingestion.ingest")
    emb = load_embedder(meta, settings.data_dir)
    # phase 5: query embeddings go through the cache (Redis or memory), keyed by embedder + index
    from ..cache import CachedEmbedder
    emb = CachedEmbedder(emb, f"{meta.get('embed_backend')}:{meta.get('embed_model')}:{meta.get('built_at')}")
    sparse = BM25SparseEncoder.from_meta(meta) if meta.get("schema", 1) >= 2 else None
    return emb, sparse, meta


@lru_cache(maxsize=1)
def _reranker():
    return build_reranker(settings.reranker, settings.rerank_model, settings.data_dir / "bm25_df.json")


def index_info() -> dict:
    return _components()[2]


def reranker_info() -> dict:
    r = _reranker()
    return {"backend": r.name, "model": r.model, "min_score": rerank_min()}


def min_score() -> float:
    if settings.min_score is not None:
        return settings.min_score
    return DEFAULT_MIN_SCORE.get(index_info()["embed_backend"], 0.5)


def rerank_min() -> float:
    return settings.min_rerank_score if settings.min_rerank_score is not None else _reranker().default_min


def embed_query(question: str) -> list[float]:
    return _components()[0].embed_query(question)


def search(vector: list[float], top_k: int, filters: dict | None = None, scope=None) -> list[Hit]:
    """Dense search only (phase 1 path)."""
    return [Hit(round(p.score, 4), p.payload, {"dense": round(p.score, 4)})
            for p in store.search(vector, top_k, filters, scope=scope)]


@lru_cache(maxsize=2)
def _registry_cached(mtime: float) -> dict:
    import json
    return json.loads(settings.registry_path.read_text(encoding="utf-8"))["docs"]


def doc_records() -> dict[str, dict]:
    """tenant/doc_id -> document record (access fields, status, validity) from the ingest registry."""
    p = settings.registry_path
    return _registry_cached(p.stat().st_mtime) if p.exists() else {}


def shared_doc(doc_id: str) -> dict | None:
    return doc_records().get(f"{settings.shared_tenant_id}/{doc_id}")


def visible_doc_ids(pr: Principal, doc_ids) -> list[str]:
    """The subset of doc_ids (any tenant) this principal may read, by document metadata."""
    recs = doc_records()
    out = []
    for d in doc_ids:
        for t in ([settings.shared_tenant_id] if pr.system else [settings.shared_tenant_id, pr.tenant_id]):
            r = recs.get(f"{t}/{d}")
            if r and can_read(pr, r):
                out.append(d)
                break
    return out


def rrf(rankings: dict[str, list[str]], k: int = 60, weights: dict[str, float] | None = None) -> dict[str, float]:
    """Reciprocal rank fusion: score(d) = sum over lists of w / (k + rank in that list)."""
    out: dict[str, float] = {}
    for name, ids_ in rankings.items():
        w = (weights or {}).get(name, 1.0)
        for rank, pid in enumerate(ids_, 1):
            out[pid] = out.get(pid, 0.0) + w / (k + rank)
    return out


def is_history_question(question: str) -> bool:
    return bool(_HISTORY.search(question))


def _scope(question: str, pr: Principal, version: str | None, as_of: str | None):
    """Version spec + Qdrant filter for this request, and what the named reference numbers mean
    for this principal: readable / not readable / superseded."""
    idx = idlookup.default_index()
    known_all, unknown = idx.lookup(question), idx.unknown(question)
    v = resolve_version(question, version, as_of)
    known, forbidden = [], []
    for raw, ds in known_all:
        ok = [d for d in ds if (r := shared_doc(d)) is None or can_read(pr, r)]
        (known if ok else forbidden).append((raw, ok or ds))
    # a superseded circular named by its number is a request for that circular (auto mode only)
    named_old = [(raw, d) for raw, ds in known for d in ds
                 if (r := shared_doc(d)) and r.get("status") in OLD_STATUSES]
    if named_old and v.source == "default" and v.mode == "current" and settings.version_mode == "auto":
        v = VersionSpec("all", None, "named_document")
    superseded = []
    if v.mode == "current":
        for raw, d in named_old:
            r = shared_doc(d)
            superseded.append((raw, d, r.get("superseded_by_ref"), r.get("superseded_on")))
    # unknown numbers: only say where they are mentioned if the user may read that document
    unknown = [(raw, visible_doc_ids(pr, where)) for raw, where in unknown]
    return v, scope_filter(pr, v), known, unknown, forbidden, superseded


def retrieve(question: str, top_k: int | None = None, filters: dict | None = None,
             mode: str | None = None, principal: Principal | None = None,
             version: str | None = None, as_of: str | None = None) -> Retrieval:
    k = top_k or settings.top_k
    mode = (mode or settings.retrieval_mode).lower()
    pr = principal or Principal.system_principal()
    emb, sparse, meta = _components()
    if sparse is None and mode != "dense":
        mode = "dense"  # phase 1 index: re-run ingestion to get BM25

    with stage("retrieval.scope") as s:
        try:
            v, scope, known, unknown, forbidden, superseded = _scope(question, pr, version, as_of)
        except NoAccess as e:
            s.note(refused=True, reason="no_access", detail=str(e))
            return Retrieval([], True, "no_access", mode=mode, reranker="none")
        s.note(tenant_id=pr.tenant_id, role=pr.role, clearance=pr.clearance, topics=len(pr.topics),
               system=pr.system, version=v.public(), forbidden=[r for r, _ in forbidden],
               superseded=[r for r, *_ in superseded])

    def finish(hits):
        for h in hits:
            h.status = status_at(h.payload, v)
        return hits

    if mode == "dense":
        with stage("retrieval.dense") as s:
            hits = finish(search(emb.embed_query(question), k, filters, scope))
            s.note(top_k=k, top_score=hits[0].score if hits else None)
        refused = not hits or hits[0].score < min_score()
        return Retrieval(hits, refused, "low_dense_score" if refused else None, mode="dense", reranker="none",
                         version=v)

    n = settings.candidates
    pool: dict[str, Hit] = {}
    rankings: dict[str, list[str]] = {}

    def add(points, key):
        out = []
        for p in points:
            pid = str(p.id)
            h = pool.setdefault(pid, Hit(0.0, p.payload, {}))
            if getattr(p, "score", None) is not None:
                h.scores[key] = round(p.score, 4)
            out.append(pid)
        return out

    # 1. exact reference numbers
    with stage("retrieval.exact_id") as s:
        pinned_docs = sorted({d for _, ds in known for d in ds})
        pinned: list[str] = []
        if pinned_docs:
            qi, qv = sparse.encode_query(question)
            pts = list(store.search_sparse(qi, qv, 6 * len(pinned_docs), filters, doc_ids=pinned_docs,
                                           scope=scope))
            pts += store.chunks_of(pinned_docs, chunk_index=0, filters=filters, scope=scope)  # title page
            pinned = list(dict.fromkeys(add(pts, "exact_id")))
            pinned_docs = sorted({pool[p].doc_id for p in pinned})  # what the scope let through
        s.note(known=[r for r, _ in known], unknown=[r for r, _ in unknown], docs=pinned_docs, chunks=len(pinned))

    # 2. dense and sparse candidates
    if mode == "hybrid":
        with stage("retrieval.dense") as s:
            rankings["dense"] = add(store.search(emb.embed_query(question), n, filters, scope=scope), "dense")
            s.note(candidates=len(rankings["dense"]), backend=meta["embed_backend"])
    with stage("retrieval.sparse") as s:
        qi, qv = sparse.encode_query(question)
        rankings["sparse"] = add(store.search_sparse(qi, qv, n, filters, scope=scope), "sparse")
        s.note(candidates=len(rankings["sparse"]), terms=len(qi))

    # 3. fusion
    with stage("retrieval.fusion") as s:
        if pinned:
            rankings["exact_id"] = pinned
        fused = rrf(rankings, settings.rrf_k, {"dense": settings.dense_weight,
                                                "sparse": settings.sparse_weight, "exact_id": 1.0})
        order = sorted(fused, key=lambda pid: -fused[pid])
        for rank, pid in enumerate(order, 1):
            pool[pid].scores["rrf"] = round(fused[pid], 5)
            pool[pid].scores["fused_rank"] = rank
        s.note(method="rrf", k=settings.rrf_k, lists=list(rankings), fused=len(order))

    # 4. rerank + in-force prior
    with stage("retrieval.rerank") as s:
        rr = _reranker()
        cand = list(dict.fromkeys(pinned + order[: settings.rerank_top_n]))
        scores = rr.score(question, [pool[p].payload for p in cand], [fused.get(p, 0.0) for p in cand])
        prior_on = settings.status_prior > 0 and not is_history_question(question)
        for pid, sc in zip(cand, scores):
            h = pool[pid]
            h.scores["rerank"] = sc
            prior = settings.status_prior * STATUS_WEIGHT.get(status_at(h.payload, v), 0.0) if prior_on else 0.0
            h.scores["prior"] = round(prior, 4)
            h.score = round(sc + prior, 4)
        pin = set(pinned) if settings.exact_id_pin else set()
        ranked = sorted(cand, key=lambda p: (p not in pin, -pool[p].score))
        if pin:
            # the named document's title page (subject, number, date) goes right after its best chunk
            titles = [p for p in ranked if p in pin and pool[p].payload.get("chunk_index") == 0]
            rest = [p for p in ranked if p not in titles]
            n_pin = sum(p in pin for p in rest)
            ranked = rest[:1] + titles + rest[1:] if n_pin else titles + rest
        s.note(backend=rr.name, model=rr.model, reranked=len(cand), status_prior=prior_on,
               top=[(pool[p].doc_id, pool[p].score) for p in ranked[:3]])

    # at most MAX_PER_DOC chunks of one document in the top k, so a second source
    # (the old circular, the related Master Direction) still makes it in
    if settings.max_per_doc > 0:
        seen: dict[str, int] = {}
        head, tail = [], []
        cap_pinned = max(settings.max_per_doc, 3)  # a document named by number may take 3
        for p in ranked:
            d = pool[p].doc_id
            seen[d] = seen.get(d, 0) + 1
            cap = cap_pinned if d in pinned_docs else settings.max_per_doc
            (head if seen[d] <= cap else tail).append(p)
        ranked = head + tail
    hits = finish([pool[p] for p in ranked[:k]])

    # 5. relevance gate
    with stage("retrieval.relevance_gate") as s:
        reason = None
        if forbidden and not known:
            reason = "not_permitted"
        elif superseded and not pinned and len(superseded) >= len(known):
            reason = "superseded_reference"
        elif unknown and not known:
            reason = "unknown_reference"
        elif not hits:
            reason = "no_hits"
        elif not pinned:
            best = max(h.scores.get("rerank", 0.0) for h in hits)
            if best < rerank_min():
                reason = "low_relevance"
            s.note(best_rerank=best, rerank_min=rerank_min())
        s.note(refused=bool(reason), reason=reason)

    return Retrieval(hits, bool(reason), reason, known, unknown, mode, rr.name, v, forbidden, superseded)
