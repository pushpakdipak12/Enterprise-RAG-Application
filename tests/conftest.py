import os, sys
from pathlib import Path

# tests use the offline lexical reranker so they are fast and give the same ranking everywhere
os.environ.setdefault("RERANKER", "lexical")
# Tests run offline by default, whatever .env or the shell holds: no live LLM calls, so the
# results don't depend on a provider's rate limits or wording. RAG_TEST_LIVE=1 keeps live models.
if os.environ.get("RAG_TEST_LIVE") != "1":
    for k, v in {"GROQ_API_KEY": "", "GEMINI_API_KEY": "", "GEN_BACKEND": "auto",
                 "ROUTER": "auto", "CRAG_GRADER": "auto", "EVAL_JUDGE": "offline"}.items():
        os.environ[k] = v
# phase 5: the older tests check traces of fresh runs and log in many times, so by default the
# answer cache is off and the rate limits are high; tests/test_phase5.py turns each one on itself
os.environ.setdefault("CACHE", "false")
for k, v in {"RATE_USER_BURST": "100000", "RATE_TENANT_BURST": "100000", "RATE_LOGIN_BURST": "100000"}.items():
    os.environ.setdefault(k, v)
os.environ.setdefault("REDIS_URL", "")   # memory cache and buckets unless a test sets them up
# phase 6: the tests' cost ledger, feedback and samples go to a temp file, not data/ops.sqlite
import tempfile
os.environ.setdefault("OPS_DB_PATH", str(Path(tempfile.mkdtemp(prefix="rag-ops-")) / "ops.sqlite"))
os.environ.setdefault("EVAL_RUNS_DIR", str(Path(tempfile.mkdtemp(prefix="rag-evalruns-"))))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
