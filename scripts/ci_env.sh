#!/bin/sh
# Print the dataset settings for CI (and docker builds), as KEY=VALUE lines, for a synthetic-rbi folder.
#   scripts/ci_env.sh ./synthetic-rbi >> "$GITHUB_ENV"
set -eu
d="${1:-./synthetic-rbi}"
if [ ! -f "$d/docs/catalog.json" ]; then
  echo "dataset not found at $d (expected $d/docs/catalog.json). Commit the synthetic-rbi folder, or set the DATASET_DIR repository variable." >&2
  exit 1
fi
d="$(cd "$d" && pwd)"
echo "DOCS_DIR=$d/docs"
echo "CATALOG_PATH=$d/docs/catalog.json"
echo "DIRECTORY_DIR=$d/sql/data"
echo "FACTS_PATH=$d/docs/facts_timeline.csv"
echo "QA_TESTSET_PATH=$d/eval/qa_testset.jsonl"
