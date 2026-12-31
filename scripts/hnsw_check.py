"""HNSW tuning check against a Qdrant server (QDRANT_URL set, e.g. docker compose up -d).

For each hnsw_ef value it runs the dense query of every test question twice, once through
the HNSW graph and once exactly (brute force), and reports how much of the exact top k the
graph found (recall vs exact) and the median latency. Pick the smallest ef that keeps recall
at 1.0 (or close) for your latency budget, then set HNSW_EF. HNSW_M and HNSW_EF_CONSTRUCT
change the graph itself: set them and re-run ingestion before checking again.

    QDRANT_URL=http://localhost:6333 python scripts/hnsw_check.py --ef 8,16,32,64,128,256

Embedded mode (no QDRANT_URL) always searches exactly, so this script needs a server.
Qdrant also skips the graph for small segments: it builds HNSW only above
QDRANT_INDEXING_THRESHOLD KB and searches exactly below HNSW_FULL_SCAN_THRESHOLD KB.
With 2,054 chunks of bge-small (384 dims, about 3 MB) both apply, so for a demo set
QDRANT_INDEXING_THRESHOLD=1 and HNSW_FULL_SCAN_THRESHOLD=1 before ingesting.
"""
from __future__ import annotations
import argparse, statistics, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402
from app.evaluation import load_questions  # noqa: E402
from app.retrieval import retriever  # noqa: E402
from app import store  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ef", default="8,16,32,64,128,256")
    ap.add_argument("--k", type=int, default=20)
    a = ap.parse_args()
    if not settings.qdrant_url:
        sys.exit("Set QDRANT_URL to a Qdrant server: embedded mode has no HNSW graph to tune.")
    info = store.get_client().get_collection(settings.collection)
    print(f"collection {settings.collection}: {info.points_count} points, status {info.status}, "
          f"indexed vectors {info.indexed_vectors_count}, hnsw {info.config.hnsw_config}")
    if not info.indexed_vectors_count:
        print("No vectors are in an HNSW graph yet (segment below the indexing threshold, or still "
              "optimizing), so every search is exact. See this script's docstring.")
    qs = load_questions(settings.docs_dir.parent / "eval" / "qa_testset.jsonl")
    vecs = [retriever.embed_query(q["question"]) for q in qs]
    exact = [[p.id for p in store.search(v, a.k, exact=True)] for v in vecs]
    print(f"{'hnsw_ef':>8} {'recall vs exact@' + str(a.k):>20} {'median ms':>10}")
    for ef in [int(x) for x in a.ef.split(",")]:
        rec, lat = [], []
        for v, ex in zip(vecs, exact):
            t = time.perf_counter()
            got = [p.id for p in store.search(v, a.k, hnsw_ef=ef)]
            lat.append((time.perf_counter() - t) * 1000)
            rec.append(len(set(got) & set(ex)) / len(ex) if ex else 1.0)
        print(f"{ef:>8} {statistics.mean(rec):>20.4f} {statistics.median(lat):>10.1f}")
    store.close()


if __name__ == "__main__":
    main()
