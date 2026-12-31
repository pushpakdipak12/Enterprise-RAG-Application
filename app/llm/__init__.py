"""Phase 5 model routing: every LLM call (answers, routing, grading, rewriting, SQL, synthesis)
goes through `router.models()`, which tries the providers in MODEL_ORDER (Groq, then Gemini) behind
their circuit breakers, with timeouts and retries. Callers keep their own last fallback (the
extractive answer, the rule router, the lexical grader)."""
