# syntax=docker/dockerfile:1
# Production image for the RBI RAG app (phase 7).
#   docker build -t rbi-rag:local .
#   docker compose up -d            # the whole stack: see docker-compose.yml
# No secret is baked in: JWT_SECRET, GROQ_API_KEY, QDRANT_API_KEY, DATABASE_URL ... come from the
# environment at run time. The dataset (synthetic-rbi) is mounted at /dataset, not copied in.

ARG PYTHON_IMAGE=python:3.12-slim

# ---------------------------------------------------------------- build stage: wheels into a venv
FROM ${PYTHON_IMAGE} AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt /tmp/requirements.txt
# the test-only packages stay out of the image
RUN grep -v -E '^(pytest|httpx|fakeredis)' /tmp/requirements.txt > /tmp/req-prod.txt \
 && pip install --upgrade pip \
 && pip install -r /tmp/req-prod.txt

# ---------------------------------------------------------------- runtime stage
FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.title="rbi-rag" \
      org.opencontainers.image.description="Multi-tenant RAG over RBI-style circulars (FastAPI, Qdrant, LangGraph)"
# No OS packages are added: scripts/setup_db.py loads the Postgres schema with psycopg when psql is
# missing, and docker-compose runs the app with `init: true` (tini) for clean signal handling.
RUN groupadd --system --gid 10001 rag && useradd --system --uid 10001 --gid rag --home-dir /app --shell /usr/sbin/nologin rag
COPY --from=build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    # where the app keeps its state (index meta, audit log, traces, ops db): a volume
    DATA_DIR=/app/data \
    # the dataset volume (mount the synthetic-rbi folder here)
    DOCS_DIR=/dataset/docs CATALOG_PATH=/dataset/docs/catalog.json \
    DIRECTORY_DIR=/dataset/sql/data FACTS_PATH=/dataset/docs/facts_timeline.csv \
    # downloaded embedding and reranker models: a volume, so a restart doesn't download them again
    MODEL_CACHE_DIR=/models FASTEMBED_CACHE_PATH=/models HF_HOME=/models/hf \
    PORT=8000 WEB_CONCURRENCY=1
WORKDIR /app
COPY --chown=rag:rag app ./app
COPY --chown=rag:rag scripts ./scripts
COPY --chown=rag:rag config ./config
COPY --chown=rag:rag tenant_docs ./tenant_docs
COPY --chown=rag:rag tests/data ./tests/data
COPY --chown=rag:rag docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 0755 /usr/local/bin/entrypoint.sh \
 && mkdir -p /app/data /models /dataset && chown -R rag:rag /app/data /models
USER rag
VOLUME ["/app/data", "/models"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os,urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.getenv('PORT','8000'), timeout=4); sys.exit(0)" || exit 1
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["serve"]
