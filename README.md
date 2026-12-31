# Enterprise-RAG-Application
Multi-tenant agentic RAG for RBI banking regulations. A LangGraph supervisor routes each question to hybrid document search (Qdrant dense + BM25, reranking), Text-to-SQL on bank data or a Neo4j knowledge graph, with role-based access, guardrails, Redis caching, RAGAS-style evals and Prometheus/Grafana monitoring.
