#!/bin/sh
# Container entrypoint.
#   serve (default)   check settings, build the index if there is none (INGEST_ON_START=true), start uvicorn
#   ingest [args]     python -m app.ingestion.ingest [args]   e.g. docker compose run --rm app ingest --rebuild
#   setup-db [args]   python scripts/setup_db.py [args]       loads the Postgres schema, creates the rag_app role
#   eval [args]       python scripts/eval_answers.py [args]
#   anything else     run as given, e.g. docker compose run --rm app python scripts/seed_users.py
set -eu

cmd="${1:-serve}"
[ $# -gt 0 ] && shift

case "$cmd" in
  serve)
    if [ -z "${JWT_SECRET:-}" ] && [ "${ALLOW_RANDOM_JWT_SECRET:-false}" != "true" ]; then
      echo "JWT_SECRET is not set. Set a long random value (python -c \"import secrets;print(secrets.token_urlsafe(48))\")," >&2
      echo "or ALLOW_RANDOM_JWT_SECRET=true for a throwaway demo (logins end on every restart)." >&2
      exit 1
    fi
    case "${JWT_SECRET:-}" in
      REPLACE_ME|change-me*|example-only*) echo "JWT_SECRET still holds the placeholder: put a real value in it first" >&2; exit 1 ;;
    esac
    if [ ! -d "${DOCS_DIR:-/dataset/docs}" ]; then
      echo "warning: ${DOCS_DIR:-/dataset/docs} not found: mount the synthetic-rbi folder at /dataset" >&2
    fi
    if [ "${INGEST_ON_START:-false}" = "true" ] && [ ! -f "${DATA_DIR:-/app/data}/index_meta.json" ]; then
      echo "no index yet: building it (INGEST_ON_START=true)"
      python -m app.ingestion.ingest --quiet
    fi
    exec uvicorn app.api.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers "${WEB_CONCURRENCY:-1}" \
         --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" --no-server-header
    ;;
  ingest)   exec python -m app.ingestion.ingest "$@" ;;
  setup-db) exec python scripts/setup_db.py "$@" ;;
  eval)     exec python scripts/eval_answers.py "$@" ;;
  *)        exec "$cmd" "$@" ;;
esac
