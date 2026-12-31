<div align="center">

# 🏦 RegIntel AI

### Multi-tenant agentic RAG for RBI banking regulations

Bank staff ask in plain English. A LangGraph agent answers from regulatory circulars, the bank's own policies, a knowledge graph and the bank's database, with citations, and only from what that user's bank and role may read.

[![CI](https://github.com/pushpakdipak12/Enterprise-RAG-Application/actions/workflows/ci.yml/badge.svg)](https://github.com/pushpakdipak12/Enterprise-RAG-Application/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-agent-1C3C3C?logo=langchain&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-hybrid_search-DC244C)
![Neo4j](https://img.shields.io/badge/Neo4j-graph-4581C3?logo=neo4j&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-RLS-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-cache-DC382D?logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)

</div>

---

## 🏗️ Architecture

<p align="center">
  <a href="docs/images/architecture.svg"><img src="docs/images/architecture.png" alt="RegIntel AI architecture: gateway, guards and cache, then a LangGraph supervisor that routes to hybrid retrieval, Text-to-SQL and a knowledge graph, then generation and an output guard" width="100%"></a>
</p>

## ✨ Highlights

- 🤖 **Agentic routing:** a LangGraph supervisor sends each question to document search, Text-to-SQL, a knowledge graph, or several in order, with follow-up memory and a corrective retrieval loop.
- 🔎 **Hybrid retrieval:** Qdrant dense + BM25, reciprocal rank fusion, cross-encoder rerank, exact circular-number lookup, and the rule *in force today* ranked first.
- 🔐 **Multi-tenant by design:** bank, role, clearance and ACL filters run *inside* every vector query. SQL is validated, rewritten to the user's bank and run under Postgres row-level security.
- 🕸️ **Knowledge graph:** 296 nodes and 2,451 edges showing which circular supersedes, amends or repeals which, and each rule's value over time.
- 🛡️ **Guardrails:** PII masking, prompt-injection blocking, and an output guard that removes unsupported sentences and made-up figures.
- ⚡ **Production basics:** API gateway with rate limits, Redis cache, Groq → Gemini → extractive fallback, and circuit breakers on every dependency.
- 📊 **Measured, not guessed:** RAGAS-style evals with a CI regression gate, 120 held-out questions, stage-level traces, Prometheus and Grafana.
- 🖥️ **9-tab dashboard:** chat with citations, evaluation, quality, models, reliability, a trace viewer and admin, each scoped to the user's bank.

## 📈 Results

| Metric | Result | Measured on |
|---|---|---|
| Retrieval recall@1 | **0.944** | 128-question test set, bge-small + cross-encoder |
| Retrieval MRR@10 | **0.967** | same run |
| Agent routing accuracy | **158 / 158** | 128 test + 30 routing questions (router tuned on these) |
| Cross-bank leaks | **0** | 53 bank-role pairs, checked point by point |
| Cached answer | **648 ms → 10 ms** | same question, Redis |
| Tests | **184 passing** | pytest with real Postgres and Redis |

> ⏳ Answer quality from the real model (faithfulness, correctness) isn't measured yet. Groq's free tier caps daily requests, so earlier runs fell back to the extractive answerer, and those scores aren't reported as the model's. A paced run on the 120 held-out questions is in progress.

## 🧰 Tech stack

| | |
|---|---|
| **Agent & LLMs** | LangGraph · Groq (GPT-OSS 120B) · Google Gemini |
| **Retrieval** | Qdrant · fastembed bge-small · BM25 · cross-encoder reranker · PyMuPDF / Docling |
| **Data** | PostgreSQL 16 (row-level security) · sqlglot · Neo4j · Redis 7 |
| **API & security** | FastAPI · JWT · bcrypt · audit log |
| **Quality & ops** | RAGAS-style evals · Prometheus · Grafana · Langfuse (optional) |
| **Delivery** | Docker · docker compose · GitHub Actions · Terraform (AWS) |

## 🚀 Quickstart

```bash
cp .env.example .env          # set JWT_SECRET, DATASET_DIR=./synthetic-rbi, optional GROQ_API_KEY
docker compose up -d --build
docker compose run --rm app setup-db --admin-url postgresql://postgres:postgres@postgres:5432/postgres
docker compose run --rm app ingest
docker compose restart app
```

Open **http://localhost:8000** and log in as `trnge1000` / `Demo@2026`. It also runs without API keys, using the extractive fallback.

📘 Full setup, configuration and evaluation guide: **[docs/SETUP.md](docs/SETUP.md)**

---

<sub>⚠️ All data is synthetic: 127 RBI-style circulars (761 pages) and 6 fictional banks with 88,734 database rows, generated for this project. None of it was issued by the Reserve Bank of India.</sub>
