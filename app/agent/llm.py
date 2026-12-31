"""The small LLM calls of the agent (router, chunk grader, query rewriter, follow-up rewriter,
SQL writer, answer synthesis), all through the phase 5 model router, always with an offline fallback.

Without any LLM key `agent_llm()` returns None and every caller uses its offline path. With a key,
`AgentLLM.chat` goes to `llm.router.models()`: Groq first, Gemini if Groq fails or its circuit is
open, each with a timeout, retries with backoff and a circuit breaker; routing, grading, rewriting
and SQL use the fast model. If every model fails, the exception reaches the caller, which falls
back to its rule-based path, and the trace shows the stage as `fallback`.
"""
from __future__ import annotations
import json, re

from ..config import settings


def _purpose_of(system: str) -> str:
    """Which model a call needs, from its system prompt (the fast model for everything but synthesis)."""
    from . import crag, memory, router
    from .supervisor import SYNTH_SYSTEM
    return {router.ROUTER_SYSTEM: "route", crag.GRADE_SYSTEM: "grade", crag.REWRITE_SYSTEM: "rewrite",
            memory.REWRITE_SYSTEM: "followup", SYNTH_SYSTEM: "synthesis"}.get(system, "agent")


class AgentLLM:
    name = "router"

    def __init__(self, router):
        self.router = router
        p = router.primary
        self.model = f"{p.name}:{p.fast_model}" if p else ""
        self.last = None   # the last ChatResult (provider, model, fallbacks)

    def chat(self, system: str, user: str, max_tokens: int = 400, json_mode: bool = False,
             purpose: str | None = None) -> str:
        purpose = purpose or _purpose_of(system)
        self.last = self.router.chat(system, user, max_tokens, json_mode, purpose=purpose)
        return self.last.text

    def json(self, system: str, user: str, max_tokens: int = 300, purpose: str | None = None) -> dict:
        text = self.chat(system, user, max_tokens, json_mode=True, purpose=purpose)
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ValueError(f"no JSON in model output: {text[:120]}")
        return json.loads(m.group(0))

    # ------------------------------------------------------------ SQL writer (validated afterwards)
    def write_sql(self, question: str, pr) -> str:
        from .sql_tool import ALLOWED_TABLES, PII_COLUMNS, PII_ROLES
        pii = "" if pr.role in PII_ROLES else (
            " Never select these PII columns: " + "; ".join(f"{t}: {', '.join(sorted(c))}" for t, c in PII_COLUMNS.items()) + ".")
        system = ("You write ONE read-only PostgreSQL SELECT over schema `bank` (tables: "
                  + ", ".join(sorted(ALLOWED_TABLES)) + "). Every table has tenant_id; do NOT filter on "
                  "tenant_id, the server scopes the query to the user's bank. No writes, no functions other than "
                  "count, sum, avg, min, max, coalesce, round, lower, upper, cast, substring. Dates are ISO strings; "
                  f"today is {settings.corpus_date}." + pii + ' Reply as JSON: {"sql": "..."}')
        return self.json(system, f"Question: {question}", 400, purpose="sql")["sql"]


def agent_llm() -> AgentLLM | None:
    if settings.gen_backend == "extractive":
        return None
    from ..llm.router import models
    r = models()
    return AgentLLM(r) if r else None
