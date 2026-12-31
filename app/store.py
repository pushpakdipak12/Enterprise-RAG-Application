"""Qdrant store: embedded local mode by default, server mode if QDRANT_URL is set.

Phase 2 collections (index schema 2) have two named vectors per point:
- "dense": the embedder's vector, cosine, HNSW index (m / ef_construct from settings)
- "bm25":  a sparse BM25 vector; Qdrant applies the IDF (modifier=IDF)
A phase 1 index (schema 1, one unnamed dense vector) still works for dense search.
"""
from __future__ import annotations
import json, uuid
from functools import lru_cache

from qdrant_client import QdrantClient, models

from .config import settings

DENSE, SPARSE = "dense", "bm25"
KEYWORD_FIELDS = ("doc_id", "ref_no", "dept_ref", "topic", "doc_type", "kind", "status",
                  "access_tier", "acl_roles", "file_sha256", "chunk_sha256")
INTEGER_FIELDS = ("chunk_index", "min_clearance", "valid_from_day", "valid_to_day", "revision")


@lru_cache(maxsize=1)
def get_client() -> QdrantClient:
    if settings.qdrant_url:
        # QDRANT_TIMEOUT_S: Qdrant Cloud can take well over the client's 5 s default to answer an upsert
        return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key,
                            timeout=settings.qdrant_timeout_s)
    settings.qdrant_path.mkdir(parents=True, exist_ok=True)
    # local mode keeps a file lock: one process at a time (stop the API before re-ingesting)
    return QdrantClient(path=str(settings.qdrant_path))


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))  # stable id -> re-ingest overwrites


def hnsw_config() -> models.HnswConfigDiff:
    return models.HnswConfigDiff(m=settings.hnsw_m, ef_construct=settings.hnsw_ef_construct,
                                 full_scan_threshold=settings.hnsw_full_scan_threshold)


def recreate_collection(dim: int):
    c = get_client()
    if c.collection_exists(settings.collection):
        c.delete_collection(settings.collection)
    c.create_collection(
        settings.collection,
        vectors_config={DENSE: models.VectorParams(size=dim, distance=models.Distance.COSINE,
                                                   hnsw_config=hnsw_config())},
        sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)},
        optimizers_config=models.OptimizersConfigDiff(indexing_threshold=settings.indexing_threshold),
    )
    # payload indexes for the access and version filters and exact-ID lookup (embedded mode
    # doesn't need them). tenant_id is a tenant index: Qdrant co-locates each tenant's points.
    if settings.qdrant_url:
        c.create_payload_index(settings.collection, "tenant_id",
                               models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True))
        for f in KEYWORD_FIELDS:
            c.create_payload_index(settings.collection, f, models.PayloadSchemaType.KEYWORD)
        for f in INTEGER_FIELDS:
            c.create_payload_index(settings.collection, f, models.PayloadSchemaType.INTEGER)
        c.create_payload_index(settings.collection, "is_latest", models.PayloadSchemaType.BOOL)


def upsert(ids: list[str], vectors: list[list[float]], payloads: list[dict],
           sparse: list[tuple[list[int], list[float]]] | None = None, batch: int | None = None):
    """Upsert in batches of QDRANT_UPSERT_BATCH (64). A batch that times out (or hits a connection
    error or 5xx) is retried up to 3 more times with exponential backoff, behind the qdrant breaker."""
    from . import resilience
    c = get_client()
    batch = batch or settings.qdrant_upsert_batch
    for i in range(0, len(ids), batch):
        pts = []
        for j in range(i, min(i + batch, len(ids))):
            vec = {DENSE: vectors[j]}
            if sparse is not None:
                vec[SPARSE] = models.SparseVector(indices=sparse[j][0], values=sparse[j][1])
            pts.append(models.PointStruct(id=ids[j], vector=vec, payload=payloads[j]))
        resilience.call("qdrant", c.upsert, settings.collection, points=pts, retries=3)


def build_filter(filters: dict | None, extra: list | None = None,
                 scope: models.Filter | None = None) -> models.Filter | None:
    """{"topic": "DL", "status": [...]} plus extra conditions, inside the request's access and
    version scope (security.policy.scope_filter). The scope's conditions are always kept: callers
    can narrow it, never widen it."""
    must = list(extra or [])
    for key, val in (filters or {}).items():
        match = models.MatchAny(any=list(val)) if isinstance(val, (list, tuple, set)) \
            else models.MatchValue(value=val)
        must.append(models.FieldCondition(key=key, match=match))
    must_not = []
    if scope is not None:
        must = list(scope.must or []) + must
        must_not = list(scope.must_not or [])
    if not must and not must_not:
        return None
    return models.Filter(must=must, must_not=must_not or None)


def schema() -> int:
    return (read_index_meta() or {}).get("schema", 1)


def _query(*args, **kwargs):
    """Every search goes through the qdrant circuit breaker (retries transient errors once)."""
    from . import resilience
    return resilience.call("qdrant", get_client().query_points, *args, **kwargs)


def search(vector: list[float], top_k: int, filters: dict | None = None, exact: bool = False,
           hnsw_ef: int | None = None, scope: models.Filter | None = None):
    """Dense search."""
    using = DENSE if schema() >= 2 else None
    res = _query(
        settings.collection, query=vector, using=using, limit=top_k,
        query_filter=build_filter(filters, scope=scope), with_payload=True,
        # embedded mode always searches exactly and warns about search params, so only send them to a server
        search_params=models.SearchParams(hnsw_ef=hnsw_ef or settings.hnsw_ef, exact=exact)
        if settings.qdrant_url else None,
    )
    return res.points


def search_sparse(indices: list[int], values: list[float], top_k: int, filters: dict | None = None,
                  doc_ids: list[str] | None = None, scope: models.Filter | None = None):
    if schema() < 2 or not indices:
        return []
    extra = [models.FieldCondition(key="doc_id", match=models.MatchAny(any=doc_ids))] if doc_ids else None
    res = _query(
        settings.collection, query=models.SparseVector(indices=indices, values=values), using=SPARSE,
        limit=top_k, query_filter=build_filter(filters, extra, scope), with_payload=True,
    )
    return res.points


def chunks_of(doc_ids: list[str], chunk_index: int | None = None, filters: dict | None = None,
              limit: int = 200, scope: models.Filter | None = None):
    """All chunks (or one chunk index) of the given documents, by payload filter."""
    extra = [models.FieldCondition(key="doc_id", match=models.MatchAny(any=doc_ids))]
    if chunk_index is not None:
        extra.append(models.FieldCondition(key="chunk_index", match=models.MatchValue(value=chunk_index)))
    from . import resilience
    pts, _ = resilience.call("qdrant", get_client().scroll, settings.collection,
                             scroll_filter=build_filter(filters, extra, scope), limit=limit, with_payload=True)
    return pts


def scroll_all(flt: models.Filter | None = None, with_vectors: bool = False, batch: int = 512):
    """Every point matching a filter (ingestion bookkeeping, tests)."""
    c, out, offset = get_client(), [], None
    while True:
        pts, offset = c.scroll(settings.collection, scroll_filter=flt, limit=batch, offset=offset,
                               with_payload=True, with_vectors=with_vectors)
        out += pts
        if offset is None:
            return out


def doc_filter(tenant_id: str, doc_id: str, revision: int | None = None) -> models.Filter:
    must = [models.FieldCondition(key="tenant_id", match=models.MatchValue(value=str(tenant_id))),
            models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]
    if revision is not None:
        must.append(models.FieldCondition(key="revision", match=models.MatchValue(value=revision)))
    return models.Filter(must=must)


def set_payload(payload: dict, flt: models.Filter):
    get_client().set_payload(settings.collection, payload=payload, points=models.FilterSelector(filter=flt))


def delete(flt: models.Filter):
    get_client().delete(settings.collection, points_selector=models.FilterSelector(filter=flt))


def count() -> int:
    c = get_client()
    if not c.collection_exists(settings.collection):
        return 0
    return c.count(settings.collection, exact=True).count


@lru_cache(maxsize=1)
def _meta_cached(mtime: float) -> dict | None:
    return json.loads(settings.index_meta_path.read_text(encoding="utf-8"))


def read_index_meta() -> dict | None:
    p = settings.index_meta_path
    return _meta_cached(p.stat().st_mtime) if p.exists() else None


def close():
    if get_client.cache_info().currsize:
        get_client().close()
        get_client.cache_clear()
