"""Settings, read from environment variables (and a .env file if present)."""
from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:  # python-dotenv is optional
    pass

APP_DIR = Path(__file__).resolve().parent.parent  # rag-app/


def _path(env: str, default: str) -> Path:
    p = Path(os.getenv(env, default))
    return p if p.is_absolute() else (APP_DIR / p).resolve()


@dataclass(frozen=True)
class Settings:
    # data
    docs_dir: Path = _path("DOCS_DIR", "../synthetic-rbi/docs")
    catalog_path: Path = _path("CATALOG_PATH", "../synthetic-rbi/docs/catalog.json")
    data_dir: Path = _path("DATA_DIR", "data")

    # vector store: QDRANT_URL set -> server mode (docker-compose), else embedded local mode
    qdrant_url: str | None = os.getenv("QDRANT_URL") or None
    qdrant_api_key: str | None = os.getenv("QDRANT_API_KEY") or None
    collection: str = os.getenv("QDRANT_COLLECTION", "rbi_docs")

    # embeddings: auto | fastembed | hash
    embed_backend: str = os.getenv("EMBED_BACKEND", "auto")
    embed_model: str = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")

    # parsing: auto (Docling if installed, else PyMuPDF) | docling | pymupdf
    pdf_parser: str = os.getenv("PDF_PARSER", "auto")
    pdf_tables: bool = os.getenv("PDF_TABLES", "true").lower() != "false"

    # chunking
    chunk_max_chars: int = int(os.getenv("CHUNK_MAX_CHARS", "1200"))
    chunk_min_chars: int = int(os.getenv("CHUNK_MIN_CHARS", "250"))

    # retrieval
    top_k: int = int(os.getenv("TOP_K", "6"))
    # below this cosine score the app says it doesn't know; empty = per-backend default
    min_score: float | None = float(os.getenv("MIN_SCORE")) if os.getenv("MIN_SCORE") else None

    # phase 2 retrieval
    # hybrid (dense + BM25 + fusion + rerank) | dense (phase 1 behaviour) | sparse
    retrieval_mode: str = os.getenv("RETRIEVAL_MODE", "hybrid")
    candidates: int = int(os.getenv("CANDIDATES", "40"))          # per retriever, before fusion
    rrf_k: int = int(os.getenv("RRF_K", "60"))
    dense_weight: float = float(os.getenv("DENSE_WEIGHT", "1.0"))
    sparse_weight: float = float(os.getenv("SPARSE_WEIGHT", "1.0"))
    # reranker: auto (cross-encoder if the model loads, else lexical) | cross-encoder | lexical | none
    reranker: str = os.getenv("RERANKER", "auto")
    rerank_model: str = os.getenv("RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")
    rerank_top_n: int = int(os.getenv("RERANK_TOP_N", "30"))
    # soft preference for in-force documents when the question isn't about the past (0 = off)
    status_prior: float = float(os.getenv("STATUS_PRIOR", "0.15"))
    # most chunks one document may take in the top k (0 = no cap)
    max_per_doc: int = int(os.getenv("MAX_PER_DOC", "2"))
    # put chunks of a document named by its reference number first
    exact_id_pin: bool = os.getenv("EXACT_ID_PIN", "true").lower() != "false"
    # below this rerank score nothing counts as relevant; empty = per-reranker default
    min_rerank_score: float | None = float(os.getenv("MIN_RERANK_SCORE")) if os.getenv("MIN_RERANK_SCORE") else None

    # HNSW (used by a Qdrant server; embedded mode always searches exactly)
    hnsw_m: int = int(os.getenv("HNSW_M", "16"))
    hnsw_ef_construct: int = int(os.getenv("HNSW_EF_CONSTRUCT", "200"))
    hnsw_ef: int = int(os.getenv("HNSW_EF", "128"))
    hnsw_full_scan_threshold: int = int(os.getenv("HNSW_FULL_SCAN_THRESHOLD", "10000"))  # KB
    # segment size (KB) above which the server builds the HNSW graph (Qdrant's default is 20000)
    indexing_threshold: int = int(os.getenv("QDRANT_INDEXING_THRESHOLD", "20000"))

    # generation: auto | groq | extractive
    gen_backend: str = os.getenv("GEN_BACKEND", "auto")
    groq_api_key: str | None = os.getenv("GROQ_API_KEY") or None
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "30"))
    max_context_chunks: int = int(os.getenv("MAX_CONTEXT_CHUNKS", "6"))

    # ---------------------------------------------------------------- phase 3: enterprise data
    # shared RBI documents get this tenant id; tenant-private documents get the tenant's number
    shared_tenant_id: str = os.getenv("SHARED_TENANT_ID", "shared")
    # tenant-private (synthetic) internal policy documents and their catalog
    tenant_docs_dir: Path = _path("TENANT_DOCS_DIR", "tenant_docs")
    tenant_catalog_path: Path = _path("TENANT_CATALOG_PATH", "tenant_docs/catalog.json")
    # tenants, roles, users and the tenant/role/topic ACL (the Postgres seed CSVs)
    directory_dir: Path = _path("DIRECTORY_DIR", "../synthetic-rbi/sql/data")

    # auth: JWT signing secret (HS256). Empty -> a random per-process secret (tokens die on restart)
    jwt_secret: str = os.getenv("JWT_SECRET", "")
    jwt_ttl_min: int = int(os.getenv("JWT_TTL_MIN", "60"))
    jwt_issuer: str = os.getenv("JWT_ISSUER", "rbi-rag")
    jwt_audience: str = os.getenv("JWT_AUDIENCE", "rbi-rag-api")
    # demo accounts written by scripts/seed_users.py (bcrypt hashes, never plain passwords)
    demo_password: str = os.getenv("DEMO_PASSWORD", "Demo@2026")
    bcrypt_rounds: int = int(os.getenv("BCRYPT_ROUNDS", "12"))

    # versioning: auto (current, unless the question asks about history or names an old circular,
    # or says "as of <date>") | current (superseded and withdrawn never retrieved) | all
    version_mode: str = os.getenv("VERSION_MODE", "auto")
    # the date the corpus statuses are computed for; "current" means as of this date
    corpus_date: str = os.getenv("CORPUS_DATE", "2026-12-27")

    # ---------------------------------------------------------------- phase 4: agentic layer
    # router: auto (LLM router if GROQ_API_KEY is set, else rules) | llm | rules
    router: str = os.getenv("ROUTER", "auto")
    # grader for the corrective retrieval loop: auto (LLM if a key is set, else lexical) | llm | lexical
    crag_grader: str = os.getenv("CRAG_GRADER", "auto")
    agent_llm_model: str = os.getenv("AGENT_LLM_MODEL", "") or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    crag_max_retries: int = int(os.getenv("CRAG_MAX_RETRIES", "2"))      # extra attempts after the first
    crag_good: float = float(os.getenv("CRAG_GOOD", "0.55"))              # chunk grade counted as relevant
    crag_bad: float = float(os.getenv("CRAG_BAD", "0.35"))                # best grade below: incorrect
    fast_path_score: float = float(os.getenv("FAST_PATH_SCORE", "0.70"))  # confident first hit skips grading
    memory_turns: int = int(os.getenv("MEMORY_TURNS", "6"))
    # SQL: auto (Postgres at DATABASE_URL if reachable, else SQLite built from the seed CSVs) | postgres | sqlite
    sql_backend: str = os.getenv("SQL_BACKEND", "auto")
    database_url: str = os.getenv("DATABASE_URL", "")   # the app's own login role, NOT a superuser
    sqlite_path: Path = _path("SQLITE_PATH", "data/bank.sqlite")
    sql_timeout_ms: int = int(os.getenv("SQL_TIMEOUT_MS", "5000"))
    sql_max_rows: int = int(os.getenv("SQL_MAX_ROWS", "200"))
    # knowledge graph: auto (Neo4j at NEO4J_URI if reachable, else the in-memory graph) | neo4j | memory
    graph_backend: str = os.getenv("GRAPH_BACKEND", "auto")
    neo4j_uri: str = os.getenv("NEO4J_URI", "")
    neo4j_user: str = os.getenv("NEO4J_USER", "neo4j")
    neo4j_password: str = os.getenv("NEO4J_PASSWORD", "")
    facts_path: Path = _path("FACTS_PATH", "../synthetic-rbi/docs/facts_timeline.csv")

    # ---------------------------------------------------------------- phase 5: safety and reliability
    # input guardrails
    guardrails: bool = os.getenv("GUARDRAILS", "true").lower() != "false"
    injection_threshold: float = float(os.getenv("INJECTION_THRESHOLD", "0.8"))   # 0..1 score that blocks
    block_off_topic: bool = os.getenv("BLOCK_OFF_TOPIC", "true").lower() != "false"
    # output guardrails: share of a sentence's content words that must appear in its sources
    grounding_min: float = float(os.getenv("GROUNDING_MIN", "0.6"))
    # rewrite = drop unsupported sentences (refuse if none is left) | refuse | flag (note only)
    grounding_action: str = os.getenv("GROUNDING_ACTION", "rewrite")
    # PII in answers: last4 = keep the last 4 characters of account, card and phone numbers | full
    answer_pii_mask: str = os.getenv("ANSWER_PII_MASK", "last4")
    # gateway
    max_body_bytes: int = int(os.getenv("MAX_BODY_BYTES", "16384"))
    rate_limits: bool = os.getenv("RATE_LIMITS", "true").lower() != "false"
    rate_user_per_min: float = float(os.getenv("RATE_USER_PER_MIN", "30"))
    rate_user_burst: int = int(os.getenv("RATE_USER_BURST", "10"))
    rate_tenant_per_min: float = float(os.getenv("RATE_TENANT_PER_MIN", "120"))
    rate_tenant_burst: int = int(os.getenv("RATE_TENANT_BURST", "40"))
    rate_login_per_min: float = float(os.getenv("RATE_LOGIN_PER_MIN", "10"))   # per client IP
    rate_login_burst: int = int(os.getenv("RATE_LOGIN_BURST", "5"))
    # Redis (cache and rate limits). Empty or unreachable -> in-process memory (one server only)
    redis_url: str = os.getenv("REDIS_URL", "")
    redis_timeout_s: float = float(os.getenv("REDIS_TIMEOUT_S", "0.5"))
    cache: bool = os.getenv("CACHE", "true").lower() != "false"
    cache_ttl_s: int = int(os.getenv("CACHE_TTL_S", "3600"))
    embed_cache_ttl_s: int = int(os.getenv("EMBED_CACHE_TTL_S", "86400"))
    cache_max_items: int = int(os.getenv("CACHE_MAX_ITEMS", "5000"))   # memory fallback only
    # model routing: providers tried in this order for every LLM call; the extractive answer is last
    model_order: str = os.getenv("MODEL_ORDER", "groq,gemini")
    # smaller model for routing, grading, query rewriting and SQL (empty = the answer model)
    groq_fast_model: str = os.getenv("GROQ_FAST_MODEL", "") or os.getenv("AGENT_LLM_MODEL", "")
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY") or None
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    gemini_fast_model: str = os.getenv("GEMINI_FAST_MODEL", "")
    # Groq GPT-OSS models (openai/gpt-oss-120b, -20b): reasoning effort low | medium | high (empty = not sent,
    # Groq's default), and extra max_tokens for the reasoning, which counts towards the reply length
    groq_reasoning_effort: str = os.getenv("GROQ_REASONING_EFFORT", "")
    groq_reasoning_extra_tokens: int = int(os.getenv("GROQ_REASONING_EXTRA_TOKENS", "0"))
    llm_retries: int = int(os.getenv("LLM_RETRIES", "2"))            # extra tries per provider, transient errors only
    retry_base_s: float = float(os.getenv("RETRY_BASE_S", "0.5"))     # backoff: base * 2^n, with jitter
    retry_max_s: float = float(os.getenv("RETRY_MAX_S", "4"))
    dep_retries: int = int(os.getenv("DEP_RETRIES", "1"))            # Qdrant, Postgres, Neo4j, Redis
    # circuit breakers: open after this many failures in a row, try again after the cool-down
    breaker_failures: int = int(os.getenv("BREAKER_FAILURES", "5"))
    breaker_reset_s: float = float(os.getenv("BREAKER_RESET_S", "30"))
    qdrant_timeout_s: int = int(os.getenv("QDRANT_TIMEOUT_S", "120"))   # Qdrant Cloud needs a long one for upserts
    qdrant_upsert_batch: int = int(os.getenv("QDRANT_UPSERT_BATCH", "64"))

    # ---------------------------------------------------------------- phase 6: evaluation and monitoring
    # Prometheus endpoint GET /metrics. METRICS_TOKEN set -> the scraper must send "Authorization: Bearer <token>"
    metrics: bool = os.getenv("METRICS", "true").lower() != "false"
    metrics_token: str = os.getenv("METRICS_TOKEN", "")
    # label request-level metrics (queries, tokens, cost, guardrail blocks, cache, 429s) with the bank's code
    metrics_tenant_labels: bool = os.getenv("METRICS_TENANT_LABELS", "true").lower() != "false"
    # model price table (USD per million tokens); the shipped prices are dated examples: check them
    prices_path: Path = _path("PRICES_PATH", "config/model_prices.json")
    # cost ledger, answer feedback and live answer samples (SQLite, one file)
    ops_db_path: Path = _path("OPS_DB_PATH", "data/ops.sqlite")
    cost_tracking: bool = os.getenv("COST_TRACKING", "true").lower() != "false"
    # who may read their own bank's cost ledger and feedback (comma-separated role codes)
    cost_reader_roles: str = os.getenv("COST_READER_ROLES", "SUPER_ADMIN,AUDITOR,COMPLIANCE_OFFICER")
    # days in cost and feedback reports are counted in this UTC offset (no tz database needed on Windows)
    report_utc_offset: str = os.getenv("REPORT_UTC_OFFSET", "+05:30")
    # online quality: share of live answers scored by the offline faithfulness scorer (0..1),
    # and whether a thumbs-down always adds its answer to the samples
    online_eval_sample_rate: float = float(os.getenv("ONLINE_EVAL_SAMPLE_RATE", "0.2"))
    online_sample_downvotes: bool = os.getenv("ONLINE_SAMPLE_DOWNVOTES", "true").lower() != "false"
    online_samples_keep_days: int = int(os.getenv("ONLINE_SAMPLES_KEEP_DAYS", "30"))
    # answer evaluation: auto (ragas with Groq or Gemini as judge when ragas is installed and a key
    # is set, else the offline scorer) | ragas | offline
    eval_judge: str = os.getenv("EVAL_JUDGE", "auto")
    eval_judge_model: str = os.getenv("EVAL_JUDGE_MODEL", "")      # empty = GROQ_MODEL / GEMINI_MODEL
    # saved answer-eval runs (JSON); the newest per question set is the baseline for the next run
    eval_runs_dir: Path = _path("EVAL_RUNS_DIR", "data/eval_runs")
    # 30 held-out questions written for phase 6 (not used for tuning)
    answer_holdout_path: Path = _path("ANSWER_HOLDOUT_PATH", "tests/data/answer_holdout.jsonl")
    # 120 more held-out questions written on 2026-12-28 from the PDF text (scripts/check_eval_set.py checks them)
    holdout120_path: Path = _path("HOLDOUT120_PATH", "tests/data/holdout120.jsonl")
    # the 128-question test set (empty = <DOCS_DIR>/../eval/qa_testset.jsonl)
    qa_testset_path: Path | None = _path("QA_TESTSET_PATH", os.getenv("QA_TESTSET_PATH")) if os.getenv("QA_TESTSET_PATH") else None

    # ---------------------------------------------------------------- phase 7: dashboard and deployment
    # who may open the ops tabs (Overview, Quality, Retrieval, Models, Reliability) of their own bank
    dashboard_roles: str = os.getenv("DASHBOARD_ROLES", "SUPER_ADMIN,AUDITOR,COMPLIANCE_OFFICER")
    # who may open the Admin tab (their bank's users, roles, ACL, documents); the audit log section
    # stays with AUDITOR and COMPLIANCE_OFFICER, as /api/audit
    admin_roles: str = os.getenv("ADMIN_ROLES", "SUPER_ADMIN,AUDITOR,COMPLIANCE_OFFICER")
    # trace summaries the dashboard keeps in memory (the trace file itself is not changed)
    dashboard_max_traces: int = int(os.getenv("DASHBOARD_MAX_TRACES", "50000"))
    # where fastembed keeps downloaded models (empty = its default); the Docker image sets /models
    model_cache_dir: str = os.getenv("MODEL_CACHE_DIR", "")

    @property
    def qdrant_path(self) -> Path:
        return self.data_dir / "qdrant"

    @property
    def id_index_path(self) -> Path:
        return self.data_dir / "id_index.json"

    @property
    def index_meta_path(self) -> Path:
        return self.data_dir / "index_meta.json"

    @property
    def registry_path(self) -> Path:
        return self.data_dir / "doc_registry.json"

    @property
    def auth_users_path(self) -> Path:
        return self.data_dir / "auth_users.json"

    @property
    def audit_log_path(self) -> Path:
        return self.data_dir / "audit_log.jsonl"

    @property
    def qa_path(self) -> Path:
        return self.qa_testset_path or (self.docs_dir.parent / "eval" / "qa_testset.jsonl")


settings = Settings()
os.environ.setdefault("RAG_TRACE_FILE", str(settings.data_dir / "traces.jsonl"))
