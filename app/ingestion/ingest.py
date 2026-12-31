"""Ingestion: catalogs + PDFs -> parse (tables kept) -> chunk -> dense + BM25 vectors -> Qdrant,
incremental by SHA-256.

    python -m app.ingestion.ingest            # incremental: only new or changed files
    python -m app.ingestion.ingest --rebuild  # drop the collection and build everything
    python -m app.ingestion.ingest --doc SYNDOC-095 --doc TRNG-POL-KYC-2026

Two catalogs are read: the shared RBI corpus (tenant "shared") and the tenant-private internal
documents (tenant_docs/catalog.json). Every chunk carries its tenant, access tier, clearance,
document ACL, validity window and file revision, which retrieval filters on inside Qdrant.

Hashing and file revisions (data/doc_registry.json keeps the history):
- file_sha256 unchanged                 -> skipped (no parse, no embedding)
- file unchanged, catalog fields changed -> payload updated in place (e.g. a circular that a new
                                           one just superseded gets status and valid_to_day)
- same bytes as another document        -> skipped and reported as a duplicate
- file changed                          -> new revision r+1: its chunks are upserted, chunks whose
                                           chunk_sha256 is unchanged reuse their old vectors, and the
                                           old revision's points get is_latest=false (kept for audit,
                                           never retrieved)
- document gone from the catalogs       -> its points are deleted (full-catalog runs only)
The first run, an index from phase 1/2 (schema < 3) or --rebuild does a full build.
"""
from __future__ import annotations
import argparse, hashlib, json, logging, os, time
from collections import Counter

from ..config import settings
from ..embeddings import build_embedder, load_embedder, BM25SparseEncoder, bm25_tokens
from ..retrieval.ids import build_mentions
from ..tracing import start_trace, stage
from .. import store
from .catalog import load_all_documents, doc_key
from .chunker import chunk_lines
from .parser import parse_pdf

log = logging.getLogger("ingest")
SCHEMA = 3


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_text(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def context_header(doc: dict, section: str | None, paragraphs: list[str]) -> str:
    """Short header prepended to each chunk before embedding, so a chunk about
    'paragraph 8.3' still carries which document, reference number and status it is."""
    bits = [doc["title"], doc["ref_no"], doc["doc_type"], doc["topic_name"],
            f"issued {doc['issue_date']}", f"status {doc['status_as_of_2026_12_27']}"]
    if section:
        bits.append(section)
    if paragraphs:
        bits.append("para " + ", ".join(paragraphs[:6]))
    return " | ".join(bits)


def doc_meta(doc: dict) -> dict:
    """The catalog-level fields every chunk of the document carries (they can change while
    the file stays the same, and are then updated in place)."""
    return {
        "title": doc["title"], "status": doc["status_as_of_2026_12_27"],
        "supersedes": doc["supersedes"], "superseded_by": doc["superseded_by"],
        "superseded_on": doc.get("superseded_on"), "superseded_by_ref": doc.get("superseded_by_ref"),
        "amends": doc["amends"], "amended_by": doc["amended_by"],
        "access_tier": doc["access_tier"], "min_clearance": int(doc["min_clearance"]),
        "acl_roles": list(doc["acl_roles"]), "applies_to": doc["applies_to"],
        "valid_from_day": doc["valid_from_day"], "effective_from_day": doc.get("effective_from_day"),
        "valid_to_day": doc["valid_to_day"], "version": doc["version"],
    }


def meta_hash(doc: dict) -> str:
    return sha256_text(json.dumps(doc_meta(doc), sort_keys=True, default=str))


def payload_for(doc: dict, chunk, idx: int, header: str, file_hash: str, parser: str = "pymupdf",
                revision: int = 1) -> dict:
    return {
        # identity
        "chunk_id": f"{doc['doc_id']}#{idx:03d}",
        "doc_id": doc["doc_id"],
        "chunk_index": idx,
        # citation fields
        "ref_no": doc["ref_no"],
        "dept_ref": doc.get("dept_ref") or "",
        "doc_type": doc["doc_type"],
        "kind": doc["kind"],
        "topic": doc["topic"],
        "topic_name": doc["topic_name"],
        "issue_date": doc["issue_date"],
        "effective_date": doc["effective_date"],
        "page": chunk.page,
        "pages": chunk.pages,
        "section": chunk.section,
        "paragraph": chunk.paragraph,
        "paragraphs": chunk.paragraphs,
        "has_table": getattr(chunk, "has_table", False),
        # access control and versioning (filtered on inside Qdrant)
        "tenant_id": doc["tenant_id"],
        "private": doc.get("private", False),
        **doc_meta(doc),
        # file revision
        "revision": revision,
        "is_latest": True,
        # provenance and hashes
        "file": doc["file"],
        "file_sha256": file_hash,
        "chunk_sha256": sha256_text(header + "\n" + chunk.text),   # what was embedded
        "text_sha256": sha256_text(chunk.text),                     # the passage alone
        "parser": parser,
        "context_header": header,
        "text": chunk.text,
    }


def point_key(p: dict) -> str:
    return f"{p['tenant_id']}/{p['doc_id']}#r{p['revision']}#{p['chunk_index']:03d}"


def parse_doc(d: dict, file_hash: str, revision: int) -> tuple[list[dict], list[str], str, int]:
    lines, n_pages = parse_pdf(d["path"], settings.pdf_parser, settings.pdf_tables)
    used = parse_pdf.last_backend
    payloads, texts = [], []
    for i, ch in enumerate(chunk_lines(lines, settings.chunk_max_chars, settings.chunk_min_chars)):
        header = context_header(d, ch.section, ch.paragraphs)
        payloads.append(payload_for(d, ch, i, header, file_hash, used, revision))
        texts.append(header + "\n" + ch.text)
    return payloads, texts, used, n_pages


# ---------------------------------------------------------------- registry

def load_registry() -> dict:
    p = settings.registry_path
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"schema": SCHEMA, "docs": {}}


def save_registry(reg: dict):
    tmp = settings.registry_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=1), encoding="utf-8")
    os.replace(tmp, settings.registry_path)


def _registry_entry(d: dict, file_hash: str, n_chunks: int, revision: int, prev: dict | None) -> dict:
    revs = list((prev or {}).get("revisions", []))
    if not revs or revs[-1]["revision"] != revision:
        revs.append({"revision": revision, "file_sha256": file_hash, "chunks": n_chunks,
                     "ingested_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return {"doc_id": d["doc_id"], "tenant_id": d["tenant_id"], "ref_no": d["ref_no"], "title": d["title"],
            "topic": d["topic"], "doc_type": d["doc_type"], "kind": d["kind"],
            "access_tier": d["access_tier"], "min_clearance": int(d["min_clearance"]),
            "acl_roles": list(d["acl_roles"]), "status": d["status_as_of_2026_12_27"],
            "valid_from_day": d["valid_from_day"], "valid_to_day": d["valid_to_day"],
            "effective_from_day": d.get("effective_from_day"),
            "superseded_by_ref": d.get("superseded_by_ref"), "superseded_on": d.get("superseded_on"),
            "file": d["file"], "file_sha256": file_hash, "meta_sha256": meta_hash(d),
            "latest_revision": revision, "revisions": revs}


def _refresh_side_indexes() -> int:
    """BM25 document frequencies (lexical reranker) and reference-number mentions, from the
    latest revision of every document."""
    from qdrant_client import models
    pts = store.scroll_all(models.Filter(must=[models.FieldCondition(key="is_latest",
                                                                     match=models.MatchValue(value=True))]))
    payloads = [p.payload for p in pts]
    df = Counter()
    for p in payloads:
        df.update(set(bm25_tokens(p["context_header"] + "\n" + p["text"])))
    (settings.data_dir / "bm25_df.json").write_text(json.dumps({"n": len(payloads), "df": df}), encoding="utf-8")
    settings.id_index_path.write_text(json.dumps(build_mentions(payloads)), encoding="utf-8")
    return len(payloads)


# ---------------------------------------------------------------- full build

def _full_build(docs: list[dict]) -> tuple[dict, dict]:
    reg = {"schema": SCHEMA, "docs": {}}
    payloads, texts, pages_total = [], [], 0
    parsers: Counter = Counter()
    seen_hash: dict[str, str] = {}
    duplicates = []
    with stage("ingest.parse_chunk") as s:
        for d in docs:
            fh = sha256_bytes(open(d["path"], "rb").read())
            if fh in seen_hash:
                duplicates.append({"doc": doc_key(d), "same_as": seen_hash[fh]})
                continue
            seen_hash[fh] = doc_key(d)
            ps, ts, used, n = parse_doc(d, fh, 1)
            parsers[used] += 1
            pages_total += n
            payloads += ps
            texts += ts
            reg["docs"][doc_key(d)] = _registry_entry(d, fh, len(ps), 1, None)
        tables = sum(p["has_table"] for p in payloads)
        s.note(docs=len(reg["docs"]), pages=pages_total, chunks=len(payloads), table_chunks=tables,
               parsers=dict(parsers), duplicates=len(duplicates))

    with stage("ingest.embed") as s:
        emb = build_embedder(settings.embed_backend, settings.embed_model, texts, settings.data_dir)
        vectors = emb.embed_documents(texts)
        s.note(backend=emb.name, model=emb.model, dim=emb.dim)

    with stage("ingest.sparse") as s:
        bm25 = BM25SparseEncoder().fit(texts)
        sparse = [bm25.encode_document(t) for t in texts]
        s.note(backend=bm25.name, avgdl=round(bm25.avgdl, 1))

    with stage("ingest.upsert") as s:
        store.recreate_collection(emb.dim)
        store.upsert([store.point_id(point_key(p)) for p in payloads], vectors, payloads, sparse)
        s.note(collection=settings.collection, points=store.count())

    save_registry(reg)
    _refresh_side_indexes()
    dup_chunks = sum(c - 1 for c in Counter(p["text_sha256"] for p in payloads).values() if c > 1)
    meta = {
        "schema": SCHEMA,
        "embed_backend": emb.name, "embed_model": emb.model, "dim": emb.dim,
        **bm25.to_meta(),
        "parsers": dict(parsers), "table_chunks": tables,
        "hnsw": {"m": settings.hnsw_m, "ef_construct": settings.hnsw_ef_construct},
        "collection": settings.collection, "docs": len(reg["docs"]),
        "private_docs": sum(d.get("private", False) for d in docs), "pages": pages_total,
        "chunks": len(payloads), "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    run = {"mode": "full", "new": len(reg["docs"]), "changed": 0, "skipped": 0, "meta_updated": 0,
           "duplicates": duplicates, "removed": [], "chunks_embedded": len(payloads), "chunks_reused": 0,
           "duplicate_chunks_across_docs": dup_chunks, "docs": {k: "new" for k in reg["docs"]}}
    return meta, run


# ---------------------------------------------------------------- incremental

def _incremental(docs: list[dict], meta: dict, prune: bool) -> tuple[dict, dict]:
    reg = load_registry()
    emb = load_embedder(meta, settings.data_dir)
    bm25 = BM25SparseEncoder.from_meta(meta)
    run = {"mode": "incremental", "new": 0, "changed": 0, "skipped": 0, "meta_updated": 0,
           "duplicates": [], "removed": [], "chunks_embedded": 0, "chunks_reused": 0, "docs": {}}
    by_hash = {e["file_sha256"]: k for k, e in reg["docs"].items()}
    with stage("ingest.incremental") as s:
        for d in docs:
            key = doc_key(d)
            fh = sha256_bytes(open(d["path"], "rb").read())
            prev = reg["docs"].get(key)
            if prev and prev["file_sha256"] == fh:
                if prev.get("meta_sha256") != meta_hash(d):
                    store.set_payload(doc_meta(d), store.doc_filter(d["tenant_id"], d["doc_id"]))
                    reg["docs"][key] = _registry_entry(d, fh, 0, prev["latest_revision"], prev)
                    run["meta_updated"] += 1
                    run["docs"][key] = "meta_updated"
                else:
                    run["skipped"] += 1
                    run["docs"][key] = "unchanged"
                continue
            if fh in by_hash and by_hash[fh] != key:
                run["duplicates"].append({"doc": key, "same_as": by_hash[fh]})
                run["docs"][key] = "duplicate"
                continue
            rev = prev["latest_revision"] + 1 if prev else 1
            payloads, texts, used, _ = parse_doc(d, fh, rev)
            # reuse the vectors of chunks whose embedded text didn't change
            old: dict[str, dict] = {}
            if prev:
                for p in store.scroll_all(store.doc_filter(d["tenant_id"], d["doc_id"], prev["latest_revision"]),
                                          with_vectors=True):
                    old[p.payload["chunk_sha256"]] = p.vector
            todo = [i for i, p in enumerate(payloads) if p["chunk_sha256"] not in old]
            vectors: list = [old[p["chunk_sha256"]][store.DENSE] if p["chunk_sha256"] in old else None
                             for p in payloads]
            for i, v in zip(todo, emb.embed_documents([texts[i] for i in todo]) if todo else []):
                vectors[i] = v
            sparse = [bm25.encode_document(t) for t in texts]
            store.upsert([store.point_id(point_key(p)) for p in payloads], vectors, payloads, sparse)
            if prev:  # only now hide the old revision, so the document is never missing
                store.set_payload({"is_latest": False, "replaced_by_revision": rev},
                                  store.doc_filter(d["tenant_id"], d["doc_id"], prev["latest_revision"]))
                run["changed"] += 1
                run["docs"][key] = f"revision {rev}"
                by_hash.pop(prev["file_sha256"], None)
            else:
                run["new"] += 1
                run["docs"][key] = "new"
            run["chunks_embedded"] += len(todo)
            run["chunks_reused"] += len(payloads) - len(todo)
            reg["docs"][key] = _registry_entry(d, fh, len(payloads), rev, prev)
            by_hash[fh] = key
        if prune:
            live = {doc_key(d) for d in docs}
            for key in [k for k in reg["docs"] if k not in live]:
                e = reg["docs"].pop(key)
                store.delete(store.doc_filter(e["tenant_id"], e["doc_id"]))
                run["removed"].append(key)
        s.note(**{k: v for k, v in run.items() if k != "docs"})
    save_registry(reg)
    meta = dict(meta)
    if run["new"] or run["changed"] or run["removed"] or run["meta_updated"]:
        n = _refresh_side_indexes()
        meta.update(docs=len(reg["docs"]), chunks=n, updated_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    return meta, run


def ingest(limit: int | None = None, doc_ids: list[str] | None = None, rebuild: bool = False) -> dict:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    docs = [d for d in load_all_documents() if not doc_ids or d["doc_id"] in doc_ids]
    if limit:
        docs = docs[:limit]
    start_trace(tenant_id="system", user_id="ingest", role="INGEST", kind="ingest")
    t0 = time.time()
    with stage("ingest", input={"docs": len(docs)}) as root:
        meta = store.read_index_meta()
        full = rebuild or not meta or meta.get("schema", 1) < SCHEMA or store.count() == 0 \
            or not settings.registry_path.exists()
        if full:
            meta, run = _full_build(docs)
        else:
            meta, run = _incremental(docs, meta, prune=not (limit or doc_ids))
        meta["seconds"] = round(time.time() - t0, 1)
        meta["last_run"] = {k: v for k, v in run.items() if k != "docs"}
        settings.index_meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        root.note(**meta["last_run"])
        root.set_output(meta["last_run"])
    return {**meta, "run": run}


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, help="only the first N documents")
    ap.add_argument("--doc", action="append", help="only this doc_id (repeatable)")
    ap.add_argument("--rebuild", action="store_true", help="drop the collection and rebuild everything")
    ap.add_argument("--quiet", action="store_true", help="print the run summary only")
    a = ap.parse_args()
    try:
        out = ingest(a.limit, a.doc, a.rebuild)
        if a.quiet:
            out = {"docs": out.get("docs"), "chunks": out.get("chunks"),
                   "run": {k: v for k, v in out["run"].items() if k != "docs"}}
        print(json.dumps(out, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
