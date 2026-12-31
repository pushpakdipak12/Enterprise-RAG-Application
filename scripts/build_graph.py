"""Build the knowledge graph (data/kg.json) and, if NEO4J_URI is set, load it into Neo4j.

    python3 scripts/build_graph.py            # writes data/kg.json; loads Neo4j when NEO4J_URI is set
    python3 scripts/build_graph.py --stats    # node and edge counts of the active backend

Re-run after ingestion (it reads data/doc_registry.json for the access fields) or when the
catalogs or the facts timeline change. Loading is idempotent (MERGE on each node's key).
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402
from app.agent import kg  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args()
    if not a.stats:
        g = kg.write_graph()
        print(f"wrote {kg.kg_path()}: {len(g['nodes'])} nodes, {len(g['edges'])} edges")
        if settings.neo4j_uri:
            print("Neo4j:", kg.load_into_neo4j(g, settings.neo4j_uri, settings.neo4j_user, settings.neo4j_password))
        kg.backend.cache_clear()
    print(json.dumps(kg.stats(), indent=1))


if __name__ == "__main__":
    main()
