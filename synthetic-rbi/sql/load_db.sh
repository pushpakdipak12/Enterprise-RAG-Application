#!/usr/bin/env bash
# Usage: ./load_db.sh [database_url]   e.g. ./load_db.sh postgresql://postgres:postgres@localhost:5432/ragbank
# Creates the bank schema and loads the synthetic CSVs. Re-running drops and recreates the schema.
set -euo pipefail
cd "$(dirname "$0")"
DB="${1:-${DATABASE_URL:-postgresql://localhost/ragbank}}"
psql "$DB" -v ON_ERROR_STOP=1 -q -f schema.sql -f load.sql
psql "$DB" -v ON_ERROR_STOP=1 -f checks.sql
