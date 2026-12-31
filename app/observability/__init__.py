"""Phase 6: Prometheus metrics, cost tracking, answer feedback and live answer sampling.

    metrics.py   the Prometheus registry, the span observer and GET /metrics
    costs.py     the model price table (config/model_prices.json) and the cost of one LLM call
    opsdb.py     SQLite ledger: one row per answered question (tokens, cost, models), feedback, live samples
    recorder.py  record_answer(): called once per answer by rag.answer() and supervisor.run()
"""
