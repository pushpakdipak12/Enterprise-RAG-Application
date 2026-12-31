# RegIntel AI: setup and build notes (phases 1-7)

> This is the full setup guide and build log. For the project overview, see the [main README](../README.md).

A multi-tenant, permission-aware question answering app over a synthetic RBI-style corpus: 127 circulars and directions (761 pages) with version chains, 13 internal documents of 6 fictional banks, and each bank's own banking data (Postgres, 19 tables, 88,734 rows). Bank staff log in and ask in plain English; a LangGraph agent answers from the documents, a knowledge graph of how the circulars replace each other, and the bank's own database, with citations, and only from what their bank and role may read. It ships with guardrails, an API gateway, caching, a backup model and circuit breakers, an evaluation suite with a regression gate, Prometheus and Grafana monitoring, a tabbed client dashboard, a Docker image, a CI/CD pipeline and AWS deployment files.

> The corpus and the banking data are synthetic. None of the documents were issued by the Reserve Bank of India, and the people and banks are fictional.

Contents: [Architecture](#architecture-all-7-phases) · [Quick start](#quick-start) · [Evaluation tab Dec 30](#evaluation-tab-dec-30-2026-offline-test-sets-and-live-questions-side-by-side) · [Eval update Dec 28](#evaluation-update-dec-28-2026-120-held-out-questions-and-live-model-runs) · [Phase 7](#what-phase-7-adds) · [3-minute demo](#3-minute-demo-script) · [Resume bullets](#resume-bullet-points) · [Phase 6](#what-phase-6-adds) · [Phase 5](#what-phase-5-adds) · [Phase 4](#what-phase-4-adds) · [Phase 3](#what-phase-3-adds) · [Phase 2](#retrieval-phase-2) · [Setup](#setup) · [API](#api) · [Configuration](#configuration) · [AWS guide](../infra/aws/README.md)

## Architecture (all 7 phases)

```
                    browser: tabbed dashboard (Chat · Overview · Evaluation · Quality · Retrieval · Models · Reliability · Traces · Admin)   [7]
                                         │  JWT (HS256, bcrypt logins)                                                     [3]
 ┌───────────────────────────────────────▼──────────────────────────────────────────────────────────────────────────────┐
 │ FastAPI  ── gateway middleware: request id · 16 KB body limit · JWT check · token-bucket limits per user/bank/IP       │ [5]
 │          ── input guard (prompt injection, abuse, off-topic) · PII masking on questions, prompts, traces, audit, answers│ [5]
 │          ── answer cache (Redis or memory, per bank and role)                                                           │ [5]
 │          ── LangGraph supervisor: rule router (LLM router with a key) → graph → documents → SQL, follow-up memory        │ [4]
 │               documents: exact circular-number lookup + dense (bge-small) + BM25 → RRF → reranker → in-force prior      │ [1,2]
 │                          every search filtered inside Qdrant by bank + role + topic ACL + clearance + latest revision   │ [3]
 │                          + version scope (in force / all / as of a date);  CRAG: grade → rewrite → retry (max 2)         │ [3,4]
 │               knowledge graph: supersedes / amends / repeals, rules and figures (in memory, or Neo4j)                   │ [4]
 │               SQL: template or LLM SQL → sqlglot validator → tenant rewrite → read-only Postgres with row-level security│ [4]
 │          ── context guard (instructions inside passages) · output guard (grounding check, citation check)               │ [5]
 │          ── model router: Groq → Gemini → extractive answer, retries with backoff, circuit breakers on every dependency │ [5]
 │          ── stage-level traces (JSON lines, Langfuse optional) · audit log · cost ledger · feedback · live sampling      │ [1,3,6]
 │          ── /metrics (Prometheus) · read APIs for the dashboard, all tenant-scoped and role-gated                        │ [6,7]
 └──────────┬─────────────────┬──────────────────┬───────────────┬──────────────────┬───────────────────────────────────┘
       Qdrant (local or Cloud)   Postgres 16        Redis 7        Neo4j (optional)   Prometheus + Grafana (5 dashboards, 13 alerts)
 ingestion: PyMuPDF (+ tables) or Docling → structure-aware chunks → SHA-256 skip of unchanged files → revisions → upsert   [1,2,3]
 quality:   scripts/eval_answers.py (RAGAS-style, offline scorer or ragas judge) → saved runs → regression gate in CI       [6,7]
 delivery:  Dockerfile (multi-stage, non-root) · docker-compose stack · GitHub Actions (lint, tests, eval gate, image) · AWS  [7]
```

| Phase | What it added |
|---|---|
| 1 | PyMuPDF parsing, paragraph chunking, Qdrant, Groq answers with citations, "I don't know", FastAPI, chat page, stage-level tracing |
| 2 | tables kept as tables (Docling optional), hybrid dense + BM25 search, rank fusion, reranker, exact circular-number lookup, HNSW settings |
| 3 | multi-tenancy, bcrypt + JWT login, tenant/role/ACL/clearance filters inside every search, SHA-256 incremental ingest, versioning, audit log, leak tests |
| 4 | LangGraph supervisor over documents, knowledge graph and tenant-safe read-only SQL; corrective retrieval loop; follow-up memory |
| 5 | input/output guardrails, PII masking, API gateway, rate limits, Redis cache, Gemini fallback, circuit breakers |
| 6 | RAGAS-style evaluation with a held-out set and a regression gate, Prometheus metrics, cost tracking, Grafana dashboards and alerts, feedback |
| 7 | tabbed client dashboard with tenant-scoped read APIs, production Docker image and full compose stack, CI/CD with the eval gate, AWS deployment (EC2 or Fargate) |

## Quick start

**On your machine (Windows, VS Code), as in earlier phases:**
```powershell
python -m pip install -r requirements.txt
python -m app.ingestion.ingest          # once; later runs skip unchanged files
python -m uvicorn app.api.main:app --reload --port 8000
# open http://localhost:8000 and log in as trnge1000 / Demo@2026
```
Your `.env` overrides (`DOCS_DIR`, `CATALOG_PATH`, `DIRECTORY_DIR`, `FACTS_PATH`, `QDRANT_URL`, `QDRANT_API_KEY`) work as before. The phase 6 chat page is still at `/classic`.

**Everything in Docker (app, Qdrant, Postgres, Redis, Prometheus, Grafana):**
```bash
cp .env.example .env                     # set JWT_SECRET; DATASET_DIR=./synthetic-rbi if the dataset is inside the app folder
docker compose build app
docker compose up -d
docker compose run --rm app setup-db --admin-url postgresql://postgres:postgres@postgres:5432/postgres
docker compose run --rm app ingest       # about 2.5 minutes with the hash embedder; longer the first time with bge-small
docker compose restart app
# http://localhost:8000 (dashboard) · http://localhost:3000 (Grafana, admin / rag-demo-grafana) · http://localhost:9090 (Prometheus)
```
With `QDRANT_URL` and `QDRANT_API_KEY` in `.env`, the app uses your Qdrant Cloud cluster instead of the local Qdrant container. If ports 5432 or 6379 are already taken on your machine, set `POSTGRES_PORT` / `REDIS_PORT` in `.env`.

**Deploy to AWS:** see [infra/aws/README.md](../infra/aws/README.md) (one EC2 instance with docker compose, or ECS Fargate with Terraform; cost estimate and teardown included).

## Evaluation tab (Dec 30, 2026): offline test sets and live questions side by side

The dashboard has a new **Evaluation** tab (between Overview and Quality) for SUPER_ADMIN, AUDITOR and COMPLIANCE_OFFICER (DASHBOARD_ROLES). Every other tab is unchanged.

How to see it on Windows with Docker (the app's code is inside the image, so rebuild it once):

```
docker compose up -d --build --force-recreate app
```

Open http://localhost:8000/#evaluation (or click Evaluation), log in as a compliance officer (password Demo@2026). To fill the offline section, run the evals once (inside the container or your venv); each run is saved under data/eval_runs and shows after "reload runs":

```
python scripts/eval_retrieval.py --set holdout120     # retrieval: recall@k, MRR, in-force first, no-answer refused
python scripts/eval_agent.py --set holdout120         # routing accuracy per category, graph, SQL, follow-ups
python scripts/eval_answers.py --set holdout120 --live   # generation metrics with the real model (pauses for Groq's limits)
```

In Docker: `docker compose exec app python scripts/eval_agent.py --set holdout120` (same for the other two). Older results already in data/ (eval_hybrid*.json, eval_agent*.json) are shown too, marked "older file".

What the tab shows:

| part | numbers | from |
|---|---|---|
| Offline: retrieval | recall@1/3/6/10, all sources in top 6, MRR@10, exact-ID hit, in-force version first, no-answer refused, answerable refused | data/eval_runs/retrieval/ (eval_retrieval.py) |
| Offline: routing | routing accuracy and per category, routing hold-out, recall@1 and MRR through the agent, graph, SQL and follow-up checks | data/eval_runs/routing/ (eval_agent.py) |
| Offline: generation | answer correctness, faithfulness, hallucination rate (1 - faithfulness), answers with an unsupported claim, answer relevance, context precision and recall, refusal accuracy, false refusal rate, routing accuracy of the run, p50/p95 latency, cost per question, who wrote the answers | data/eval_runs/answers-*.json (eval_answers.py) |
| Live | questions, answers by a real model vs the extractive fallback vs the cache, hallucination rate (sentences the output guard found unsupported, split model/fallback), "I don't know" rate, sampled faithfulness and LLM-judge score, thumbs up/down, answer cache and embedding cache hit rates (Redis or memory, plus this server's counts since start), CRAG retries, top rerank score, how questions were routed, p50/p95/p99 latency, cost per question, charts per hour or day, the latest questions | your bank's traces, the cost ledger, feedback and live samples |
| Offline next to live | the same metric from the chosen test set and from the live window in one table | both |

The live section refreshes every 15 seconds while the tab is open (untick "refresh every 15 s" to pause), with a window from the last hour to the last 30 days. Live questions have no reference answers, so answer correctness, recall and routing accuracy are offline only; live shows how questions were routed instead. Runs and answers that came from the extractive fallback are labelled, so its numbers are never shown as the model's. A metric with no data shows a dash.

APIs: `GET /api/dashboard/evaluation/offline` and `GET /api/dashboard/evaluation/live?hours=24`. Code: app/dashboard/evaluation.py, the trace index (app/dashboard/traceindex.py) now also reads the output guard, the embedding cache and who wrote each answer. Tests: tests/test_eval_tab.py.

## Evaluation update (Dec 28, 2026): 120 held-out questions and live model runs

**Why the first generation scores were not GPT-OSS scores.** In the Dec 28 run, `eval_answers.py` printed
`answers by {'groq': 6, 'extractive': 101, 'none': 21}`: only 6 answers came from Groq. Groq's free plan
([rate limits page](https://console.groq.com/docs/rate-limits), read Dec 28, 2026) allows `openai/gpt-oss-120b`
and `openai/gpt-oss-20b` 10 requests per minute, 100 requests per day, 8K tokens per minute and 200K tokens per day
each. The agent made several model calls per question (LLM router, LLM grader, rewrites, answer), the 429s opened
the Groq breaker, and the extractive answerer took over. Those faithfulness and correctness numbers describe the
fallback, judged by the offline scorer.

**What changed**

| Piece | What it does now |
|---|---|
| `tests/data/holdout120.jsonl` | 120 new questions written from the PDF text, never used for tuning: 28 current rules (mostly provisions the QA generator never asked about), 16 history, 6 future-dated, 10 draft vs in force, 10 supersession, 12 exact reference, 12 cross-document, 14 no-answer, 4 SQL + document, 3 permission, 3 private bank documents, 2 follow-up conversations |
| `scripts/check_eval_set.py` | checks the set against the corpus: 181 evidence strings found in the source PDFs, every reference number real, no-answer topics absent from all 140 PDFs, no question near-copies the 158 older ones |
| `scripts/eval_answers.py --live` | asks for real model answers: rules router + lexical grader (about one model call per question), a pause between questions, waits on per-minute 429s and asks again, stops on a daily limit and `--resume`s later, records who wrote every answer (`answered_by`), computes the headline metrics only on model-written answers and exits 2 with a warning when more than 10% fell back |
| `app/llm/router.py` | `recording()` logs every provider try; `rate_limit_info()` reads Groq's "per minute" / "per day" and "try again in 6.75s"; a daily quota is no longer retried |
| `app/quality/ragas_judge.py` | `EVAL_JUDGE_PROVIDER` (auto = Gemini first, so judging doesn't spend Groq's quota), one call at a time with retries, `--judge-metrics` to judge fewer metrics, `--rejudge` to judge a saved run later |
| `eval_retrieval.py`, `eval_agent.py` | `--set holdout120`; questions with `as_tenant` run as that bank's user; graph, SQL and follow-up checks read each question's own ground truth |

**Sandbox numbers on the 120 held-out questions** (hash embedder, lexical reranker, no LLM; re-run on your machine):
recall@1 0.854 (0.953 on the tuned 128), recall@3 0.981, all sources in top 6 0.777, MRR@10 0.916, exact-ID 1.000,
in-force first 0.985, no-answer refused by retrieval 11/14, 2 answerable questions refused, permission 3/3.
Routing 108/120 (the rules miss 8 of 10 supersession questions phrased as "still applicable?", "what happened to…",
"has it been amended?"), graph supersession 2/10, SQL counts 3/4, follow-up turns 1/6 without an LLM rewriter.
These misses were left as they are: fixing them on this set would make it a tuning set.

**Run it on your machine (PowerShell)**
```powershell
python scripts/check_eval_set.py --against-existing
python scripts/eval_retrieval.py --set holdout120
python scripts/eval_agent.py --set holdout120
$env:GROQ_REASONING_EFFORT = "low"            # GPT-OSS: fewer tokens per answer
python scripts/eval_answers.py --set holdout120 --live --pause 20 --judge offline
# if it stops on the daily limit:
python scripts/eval_answers.py --set holdout120 --live --pause 20 --judge offline --resume
# judge the saved answers with Gemini later (pip install "ragas==0.4.4" langchain-google-genai):
$env:EVAL_JUDGE_PROVIDER = "gemini"
python scripts/eval_answers.py --rejudge (Get-ChildItem data\eval_runs\answers-holdout120-live-offline-*.json | Sort-Object Name | Select-Object -Last 1).FullName --judge ragas
```

**The five generation metrics in plain words**
- **Faithfulness**: of the claims in the answer, the share the retrieved passages support. Low means the model added things the documents don't say.
- **Answer relevance**: how directly the answer addresses the question asked, whether or not it is right.
- **Context precision**: whether the passages that matter are ranked near the top of what was retrieved.
- **Context recall**: the share of the reference answer's facts that the retrieved passages contain. Low means retrieval missed something.
- **Answer correctness**: how well the answer's facts match the reference answer (statement-level F1, plus a small similarity term).

## What phase 7 adds

### Client dashboard (`GET /`)

Plain HTML, CSS and JavaScript served by FastAPI from `app/api/static/` (`dashboard.html`, `dashboard.js`, `dashboard.css`): no build step, no CDN, no inline script (the page is served with a strict Content-Security-Policy). Charts are small hand-drawn SVGs. The period picker (1 to 90 days) applies to every tab.

| Tab | What it shows | Who sees it |
|---|---|---|
| **Chat** | answers with clickable citations; a citation opens a **source preview** (passage, document metadata, which circular replaced it, ingested revisions); thumbs up/down; **View trace** opens the request in Traces | everyone |
| **Overview** | your bank's questions per day, p50 and p95 latency, error rate, answers that needed a fallback, blocked requests, 429s, LLM cost and cost per question | `DASHBOARD_ROLES` |
| **Quality** | latest saved eval runs per question set (all metrics, gate result, per category), eval scores over time, your bank's thumbs up/down by day, sampled live answers with their faithfulness | `DASHBOARD_ROLES` |
| **Retrieval** | answer-cache hit rate, share of questions the CRAG loop retried and extra attempts, "I don't know" rate, why questions got no answer, the documents cited most | `DASHBOARD_ROLES` |
| **Models** | calls, errors, tokens, latency and cost per provider and model; fallbacks from one model to the next; cost by purpose (answer, route, grade, rewrite, sql) | `DASHBOARD_ROLES` |
| **Reliability** | circuit breaker trips and refused calls, dependency failures and timeouts, 429/503/413 per day and per dependency, the breakers' state now | `DASHBOARD_ROLES` |
| **Traces** | searchable request list (question, trace id, request id, user, failing stage, error text), filters for failed / degraded / blocked / slow, **failed requests in red**; click one for its **stage tree**: every stage nested under its parent, with status, latency bar, input, output, error and details, failed stages expanded and red | everyone: own requests; AUDITOR and COMPLIANCE_OFFICER: the whole bank's |
| **Admin** | your bank's users (emails masked), roles and clearances, the topic ACL as a matrix, documents and their versions (shared + your bank's, metadata only, with "you may read"), audit log with an action filter | `ADMIN_ROLES`; the audit log section only AUDITOR and COMPLIANCE_OFFICER |

`DASHBOARD_ROLES` and `ADMIN_ROLES` default to `SUPER_ADMIN,AUDITOR,COMPLIANCE_OFFICER`. With the demo logins: `trnge1000` (compliance) sees all 8 tabs, `trnge1003` (branch ops) sees Chat and their own Traces, `trnge1001` (super admin) sees the ops tabs and Admin but no audit log and no documents.

**How to debug a bad answer:** in Chat, click **View trace** under it; or in Traces pick "failed" or "slower than 2000 ms", click a row, and read the stage tree: the failing stage is red and expanded, with its error, input and output. The first failure is also shown at the top.

**Read APIs** (`app/api/dashboard_api.py`; data from `app/dashboard/`):

```
GET /api/dashboard/tabs                       tabs and admin sections for your role
GET /api/dashboard/overview|quality|retrieval|models|reliability?days=
GET /api/dashboard/traces?q=&status=&kind=&min_ms=&days=&limit=&before=&mine=
GET /api/dashboard/traces/{trace_id}          one trace as a stage tree
GET /api/admin/users|roles|acl|documents      your bank's users, the roles, your bank's ACL, documents and versions
GET /api/documents/{doc_id}                   source preview: metadata and version chain, if your role may read it
GET /api/audit?action=                        (phase 3 endpoint, now with an action filter)
```

Tenant isolation is the same rule as everywhere else: the bank always comes from the verified token, never from a parameter (`?tenant_id=` is ignored), and each reader filters on it. A refused tab is a 403 with an `access_denied` audit entry; another bank's trace or document is a 404, the same as one that doesn't exist. The numbers come from your bank's traces (`app/dashboard/traceindex.py` reads the trace file incrementally and keeps one small summary per request, at most `DASHBOARD_MAX_TRACES`), the cost ledger, feedback and live samples (phase 6) and the audit log. Eval scores are computed on the shared test sets, so every bank sees the same ones.

### Docker

- `Dockerfile`: multi-stage (dependencies built into a venv, then copied into a clean `python:3.12-slim`), runs as the non-root user `rag` (uid 10001), `HEALTHCHECK` on `/api/health`, volumes `/app/data` (index metadata, audit log, traces, ops db) and `/models` (downloaded embedding and reranker models, `MODEL_CACHE_DIR`), no OS packages added, no secrets baked in (`.dockerignore` keeps `.env`, `data/` and the dataset out). The entrypoint refuses to start without `JWT_SECRET` (or with a placeholder), and takes `serve`, `ingest`, `setup-db` and `eval` as commands.
- `docker-compose.yml`: app + Qdrant + Postgres + Redis + Prometheus + Grafana, Neo4j with `--profile graph`. The dataset is mounted read-only at `/dataset` from `DATASET_DIR` (default `../synthetic-rbi`; `./synthetic-rbi` when it is inside the app folder), and the container's paths win over the Windows paths in your `.env`, so one `.env` serves both. The app container has a read-only root filesystem and `no-new-privileges`; database, cache and monitoring ports listen on 127.0.0.1 only. You can still start only some services and run the app on your machine as in phases 4-6 (then set `PROMETHEUS_CONFIG=prometheus.yml`).
- `scripts/setup_db.py` now loads the schema with psycopg when `psql` isn't installed (Windows, the image).

### CI/CD (`.github/workflows/ci.yml`)

`lint` (ruff, real errors only: `ruff.toml`) → `test` (pytest with Postgres 16 and Redis 7 service containers, on an index built from the dataset) → `eval` (the regression gate: `scripts/eval_answers.py` on the 128 test and 30 held-out questions with the offline scorer, compared with `ci/eval-baseline/*.json`; fails when a metric drops by more than 0.03), and in parallel `image` (builds the image and smoke-tests it: health, non-root, dashboard). `push` sends the image to GHCR (and Amazon ECR when `AWS_ROLE_ARN` is set) on `main`, **off until you turn it on** with the repository variable `ENABLE_IMAGE_PUSH=true`, or by hand (Run workflow, push = true).

CI needs no API key: it uses the hash embedder, the lexical reranker and the extractive answer, so its scores match the stored baseline exactly. The jobs expect the dataset at `./synthetic-rbi` in the repository (or set the repository variable `DATASET_DIR`). When a change is meant to move the scores, run the eval without `--no-save` and copy the new run into `ci/eval-baseline/`.

### AWS

`infra/aws/`: the EC2 path (`ec2/compose.ec2.yml` with Caddy for HTTPS, `ec2/user-data.sh`), the Fargate path (`terraform/`: ECR, ECS Fargate with a Redis sidecar, load balancer, EFS, Secrets Manager, CloudWatch, optional RDS; `Dockerfile.dataset` bakes the synthetic dataset into the image for Fargate), and [the step-by-step guide](../infra/aws/README.md) with an estimated monthly cost and a teardown section. Nothing was deployed: every step is for you to run in your own account.

### What ran where (phase 7)

| Part | In the build sandbox | On your machine |
|---|---|---|
| Dashboard and read APIs | ran: 18 new tests (role gating, tenant isolation of every read, trace index, stage tree, source preview access, pages); every tab clicked through in a headless DOM (jsdom) against the running server as compliance officer, branch ops, super admin and another bank's compliance officer, with no JavaScript errors | open http://localhost:8000; not looked at in a real browser here (no browser could be installed), so check the layout yourself |
| Docker image | built (958 MB, mostly onnxruntime, PyMuPDF and langgraph); runs as uid 10001 with a read-only root filesystem; healthcheck healthy | `docker compose build app` |
| Full compose stack | ran: app + Qdrant 1.21 + Postgres 16 + Redis 7 + Prometheus 3.5 + Grafana 11.3; `setup-db` loaded 88,734 rows without psql; ingest in the container built 2,067 chunks in Qdrant in 2.5 minutes; 18 chat questions as 3 users; Prometheus scraped the app, 13 alert rules loaded; **Grafana ran for the first time**: 5 dashboards provisioned, all 63 panel queries answered through Grafana with no errors (24 had data from this short run) | `docker compose up -d` |
| CI workflow | not run on GitHub. Checked with actionlint, and every step was run by hand on a fresh copy with the dataset inside the app folder: lint clean, 170 tests pass (2 skip), both eval gates pass against the stored baseline (identical scores), and a raised floor makes the gate fail (exit 1) | push to GitHub; the first run builds the index in the test job |
| EC2 compose with Caddy | ran here: dashboard through Caddy on port 80, `/metrics` blocked (404), app healthy; Caddyfile validated with and without a domain | infra/aws/README.md, part E |
| Fargate Terraform | `terraform validate` passes with the real AWS provider 5.80; never planned or applied (no AWS account here) | part F |
| AWS costs | estimates only, not checked against AWS pricing today | check in the AWS Pricing Calculator |

## 3-minute demo script

Before: `docker compose up -d` (or uvicorn), index built, browser at http://localhost:8000. With a Groq key the answers are written by the LLM; without one you see the extractive answer, which is fine for the demo.

1. **(0:00) Log in** as `trnge1000` (Tarangini Bank, compliance officer, password `Demo@2026`). "Every user belongs to one of 6 banks and has a role; the header shows bank, role and clearance. The tabs you get depend on your role."
2. **(0:20) Chat, a cited answer.** Ask *What is the cap on Default Loss Guarantee cover for digital lending?* Click citation [1]: the source preview shows the passage, the circular's status and which later circular replaced which. "Hybrid search: exact circular numbers, dense and BM25, fused and reranked, filtered by bank, role and version inside Qdrant."
3. **(0:50) Follow-up and agent routing.** Ask *What is the cooling-off period for digital loans up to one year?* then *And for longer loans?* (the follow-up is rewritten from memory). Then *Which tenant was penalised in Press Release: 2025-26/SYN-0219, and how many open fraud alerts does that tenant have in the database?*: the badges show it used the knowledge graph, the documents and SQL, and the SQL panel shows the tenant-scoped query.
4. **(1:30) Tenant isolation.** Ask *What is the internal threshold for escalating a high-value cash deposit?*: Rs 5 lakh, from Tarangini's own internal policy. Log out, log in as `vdkse1000` (Vedaksha) and ask the same: Rs 7 lakh, from Vedaksha's policy. "Same question, different bank, different private document; neither can see the other's." Optional: `trnge1003` (branch ops) asking *Within how many hours must the fraud war room be convened?* gets "I don't know": the fraud playbook is restricted.
5. **(2:05) Traces.** Back as `trnge1000`, click **View trace** under an answer: the stage tree (gateway, guardrails, routing, retrieval stages, grading, synthesis, output guard) with timings. Switch the filter to **failed** and open a red one: the failing stage, its error and input. "This is how I debug a bad answer."
6. **(2:30) Overview, Quality, Reliability.** Overview: p95 latency, error rate, cost per day for this bank only. Quality: eval scores with the regression gate, thumbs up/down. Reliability: breaker trips and 429s. Admin: the ACL matrix.
7. **(2:50) Close.** "It's one Docker image; CI runs the tests and blocks a merge if answer quality drops by more than 3 points; the AWS guide deploys it on one EC2 instance or on Fargate with Terraform." Optionally show Grafana at :3000.

## Resume bullet points

Numbers marked † were measured in the build sandbox with the offline hash embedder and the lexical reranker (no model download was possible there), and the answer scores also on extractive (no-LLM) answers judged by the offline scorer, because no LLM key was available. Re-run `python scripts/eval_retrieval.py` and `python scripts/eval_answers.py` with bge-small, the cross-encoder and your Groq key, and replace them with your own numbers. Retrieval and routing were tuned on the 128-question test set, so those figures are optimistic; the 30 held-out questions were never used for tuning.

- Built a multi-tenant, permission-aware RAG platform for regulatory Q&A over 127 RBI-style circulars (761 pages) and 6 banks' private documents and data, with FastAPI, Qdrant, LangGraph, Postgres and Redis.
- Raised top-1 retrieval accuracy from 52% to 95%† and "in-force document ranked first" from 61% to 100%† with hybrid dense + BM25 search, reciprocal rank fusion, reranking, exact circular-number lookup and an in-force prior (128-question test set, tuned on it).
- Enforced tenant, role, topic-ACL and clearance filters inside every vector search, with JWT auth, bcrypt, Postgres row-level security and an audit log; leak tests across 53 tenant-role pairs found zero cross-tenant results.
- Designed a LangGraph agent that routes between document retrieval, a knowledge graph of 296 nodes and 2,451 edges (circular supersessions and rules) and tenant-safe read-only SQL, with a corrective retrieval loop (max 2 retries) and follow-up memory; routing 128/128 on the test set.
- Added production safety: prompt-injection and PII guardrails, an API gateway with per-user and per-bank rate limits, a Redis answer cache (one cached answer: 648 ms to 10 ms), Groq → Gemini → extractive model fallback and circuit breakers on every dependency.
- Built a RAGAS-style evaluation pipeline with a 30-question held-out set and a CI regression gate: answer correctness 0.76†, context recall 0.91-0.94†, refusal accuracy 100% on no-answer and permission questions†.
- Instrumented every pipeline stage with traces, Prometheus metrics, per-bank cost tracking and 5 Grafana dashboards with 13 alert rules, plus a tabbed client dashboard with a searchable stage-level trace viewer.
- Shipped it as a non-root multi-stage Docker image with a 6-service compose stack, a GitHub Actions pipeline (lint, 170 tests, eval gate, image build) and AWS deployment on EC2 or ECS Fargate with Terraform.

## What phase 6 adds

```
every traced stage ──> span observer ──> Prometheus metrics (GET /metrics)
  (gateway, guards, cache,        │           route · stage · outcome · guardrail reason · cache · provider/model/purpose
   llm.<provider>, breakers...)   │           tokens · cost · breaker state · 429s · feedback · eval scores   (label: bank code)
                                  └──> per-trace LLM calls ──> priced with config/model_prices.json
answer done ──> recorder ──> cost ledger (data/ops.sqlite): one row per question, split by model and purpose
                      └──> live sample (ONLINE_EVAL_SAMPLE_RATE, every thumbs-down) ──> offline faithfulness score
thumbs up/down (chat page) ──> POST /api/feedback (only on your own answer, by trace id)

scripts/eval_answers.py ──> 128 test + 30 held-out questions ──> offline scorer or ragas judge
                       ──> data/eval_runs/*.json ──> compared with the previous run ──> exit 1 on regression (CI)
Prometheus (scrape + 13 alert rules) ──> Grafana: overview · quality · retrieval · models and cost · reliability
```

### Results (this sandbox: no Groq or Gemini key, so every answer is the extractive no-LLM answer, judged by the offline scorer)

| metric | test set (128, tuned on) | held-out (30, new) |
|---|---|---|
| faithfulness | 0.997 | 1.000 |
| answer relevance | 0.619 | 0.671 |
| context precision | 0.968 | 0.962 |
| context recall | 0.913 | 0.944 |
| answer correctness | 0.756 | 0.759 |
| refusal accuracy (no-answer and permission questions refused) | 1.00 (21/21) | 1.00 (3/3) |
| false refusals (answerable but "I don't know") | 0.000 | 0.037 (1/27) |

How to read them:
- **Faithfulness near 1 means little here**: the extractive answer is copied from the passages, so it can't say anything they don't. It becomes a real check once Groq writes the answers. Run the eval again with your key.
- **Weakest kinds of question** (answer correctness): draft vs in force (0.23 test, 0.39 held-out), coming changes on the held-out set (0.31) and cross-document (0.53). The passages are found (context recall 0.91 to 0.94), but the extractive answer quotes the rule in force and doesn't say what the draft or the issued-but-not-yet-effective circular changes. An LLM answer should close most of this; the eval will show it.
- **The held-out set caught one real miss**: H027 ("How many free full credit reports per calendar year can a customer get today, and will that change?") was routed to SQL only (the word "customer"), so the documents were never searched. I left it unfixed: fixing it on the held-out set would make the set tuned too.
- Answer relevance is the roughest offline metric (share of the question's key words and figures the answer repeats); use it for changes between runs, not as an absolute score.
- The offline scorer's splitting and stop words were adjusted once after reading held-out answers (FAQ questions inside answers, "originally / now" wording). The app itself was not changed for the held-out set.

### Answer evaluation

```bash
python3 scripts/eval_answers.py                        # both sets through the agent (/api/chat), saved and compared
python3 scripts/eval_answers.py --set holdout          # just the 30 held-out questions (about 1 minute)
python3 scripts/eval_answers.py --endpoint ask         # the /api/ask pipeline instead of the agent
python3 scripts/eval_answers.py --judge offline        # force the offline scorer even with a key
python3 scripts/eval_answers.py --max-drop 0.03 --floor faithfulness=0.8 --floor refusal_accuracy=1   # CI gate
```

Metrics (RAGAS names): **faithfulness** (share of the answer's statements supported by the passages and facts it was given), **answer relevance**, **context precision** (are the relevant chunks ranked first), **context recall** (does the context hold what the expected answer needs) and **answer correctness** (against the expected answer). "No answer" and permission questions are scored by rule: right only when refused.

Two judges, and every run says which one ran (`judge` in the JSON and in the printout):
- **ragas** (`app/quality/ragas_judge.py`): the ragas library with Groq (or Gemini) as judge and the app's own embedder. Install it with `python -m pip install ragas langchain-groq` (or `langchain-google-genai`) and set `GROQ_API_KEY`. `EVAL_JUDGE_MODEL` picks the judge model. ragas telemetry is turned off. The judge sees the questions, answers and passages (synthetic here; think twice before judging real bank data with an outside model). The offline scores are saved next to the judge's in every row.
- **offline** (`app/quality/scorer.py`): no model, no network. It compares figures (amounts like Rs 2,00,000 or 5 lakh, percentages, dates in any common format, durations, reference numbers) and content words. It can't judge paraphrases with no shared words or a negation; the ragas judge can.
`EVAL_JUDGE=auto` (default) uses ragas when it's installed and a key is set, else offline.

The held-out set (`tests/data/answer_holdout.jsonl`): 30 questions written for phase 6 from the corpus, on rules the test set doesn't ask about (17 rules in force today, 6 "what was it in 2022 and what is it now", 3 draft vs in force, 2 coming changes, 3 not in the corpus). Every expected value was checked against the PDF text. Each run is saved as `data/eval_runs/answers-<set>-<judge>-<time>.json` (every question with its answer, scores and unsupported statements) and `latest-<set>-<judge>.json`, which `/metrics` exposes as `rag_eval_score`. The comparison is against the previous run of the same set and judge (or `--baseline file.json`); a metric that drops more than `--max-drop` (0.03) or sits under a `--floor` fails the run with exit code 1.

### Prometheus metrics (`GET /metrics`)

| area | metrics |
|---|---|
| HTTP | `rag_http_requests_total{route,method,status}`, `rag_http_request_duration_seconds{route,method}` (route templates such as `/api/chat/{conversation_id}`; gateway 401/413/429 count too) |
| stages | `rag_stage_duration_seconds{stage,status}`, `rag_stage_errors_total{stage}` from every traced stage |
| answers | `rag_queries_total{endpoint,tenant,outcome}`, `rag_query_duration_seconds{endpoint,cache}`, `rag_answers_by_generator_total`, `rag_answers_degraded_total`, `rag_agent_routes_total{tool}`, `rag_crag_retries_total`, `rag_retrieval_top_score`, `rag_retrieval_refusals_total{reason}`, `rag_answer_citations` |
| guardrails | `rag_guardrail_blocks_total{stage,reason,tenant}`, `rag_guardrail_rewrites_total`, `rag_context_chunks_dropped_total`, `rag_pii_masked_total{where}` |
| cache | `rag_answer_cache_lookups_total{tenant,result}`, `rag_cache_events_total{kind,event}`, `rag_cache_fallbacks_total` |
| models | `rag_llm_calls_total{provider,model,purpose,status}`, `rag_llm_call_duration_seconds`, `rag_llm_fallbacks_total{from_provider,to_provider}`, `rag_llm_tokens_total{provider,model,direction,tenant}`, `rag_llm_tokens_estimated_total` |
| cost | `rag_llm_cost_usd_total{provider,model,tenant}`, `rag_query_cost_usd{endpoint}`, `rag_cost_today_usd{tenant}`, `rag_queries_today{tenant}`, `rag_llm_unpriced_calls_total` |
| reliability | `rag_breaker_state{dependency}` (0 closed, 1 half open, 2 open), `rag_breaker_trips_total`, `rag_breaker_transitions_total`, `rag_breaker_rejections_total`, `rag_dependency_failures_total`, `rag_gateway_refusals_total{decision}`, `rag_rate_limited_total{scope,tenant}` |
| quality | `rag_feedback_total{tenant,rating}`, `rag_online_faithfulness{tenant,endpoint}`, `rag_online_samples_total{tenant,reason}`, `rag_eval_score{set,judge,metric}`, `rag_eval_run_timestamp_seconds` |

Labels stay few and bounded: the bank's code (TRNG, VDKS, ARND, PGST, KSTJ, NLPL; `shared` for the system principal; `METRICS_TENANT_LABELS=false` gives one `all`), route templates, stage names from the code, provider, model, purpose and reason codes. Never a user id, a question, a trace id or an error text (a test checks this). Set `METRICS_TOKEN` to make the endpoint need a bearer token. Counters are per process: run one uvicorn worker (several workers need prometheus_client's multiprocess mode, phase 7).

### Cost tracking

Prices live in `config/model_prices.json` (`PRICES_PATH`), USD per million input and output tokens, looked up as `provider/model`, then `provider/*`. **The shipped prices are examples dated 2026-12-27, not checked against the providers' current pages: check and edit them.** The app re-reads the file when it changes. A model missing from the table is counted at 0 and shows as unpriced (`rag_llm_unpriced_calls_total`, `unpriced_calls` in the API, and an info alert). When a provider sends no token counts, they are estimated (4 characters a token) and marked `tokens_estimated`.

Every answer carries `cost` (LLM calls, tokens in and out, USD, and the split by model and purpose: answer, route, grade, rewrite, sql, synthesis), and one ledger row is written to `data/ops.sqlite` (`OPS_DB_PATH`) with the bank, user, role and endpoint. A cache hit costs 0. Reports, for `COST_READER_ROLES` (SUPER_ADMIN, AUDITOR, COMPLIANCE_OFFICER) of the same bank only, with the bank taken from the token:

```
GET /api/costs?days=30&group_by=day|user|role|endpoint|model   totals and groups, USD and INR (example rate in the price file)
GET /api/costs/queries?limit=50&user_id=                       the latest questions with tokens, cost and models
```
Days are counted in `REPORT_UTC_OFFSET` (+05:30). The chat page shows each answer's calls, tokens and cost under it.

### Feedback and online quality

The chat page has thumbs up and down (and an optional comment, PII-masked) under every answer. `POST /api/feedback {trace_id, rating, comment}` accepts a vote only from the user who got that answer; anyone else, in the same bank or another, gets the same 404 as an unknown id. One vote per answer and user (a new vote replaces the old one). Readers see their bank's votes and up-rate by day at `GET /api/feedback`.

Live answers are sampled for quality: `ONLINE_EVAL_SAMPLE_RATE` (0.2) of real users' answers, and every thumbs-down, are scored at once with the offline faithfulness scorer against the passages and facts the answer was given, and stored (PII-masked, kept `ONLINE_SAMPLES_KEEP_DAYS`, 30). `GET /api/quality/samples` shows them (`?text=true` for the text). `python3 scripts/score_live.py` adds the ragas judge's faithfulness to samples that don't have one yet.

### Grafana, Prometheus and alerts

```bash
docker compose up -d prometheus grafana      # with the app running on your machine (uvicorn, port 8000)
# Prometheus  http://localhost:9090  (Status > Targets should show rag-app UP; Alerts lists the 13 rules)
# Grafana     http://localhost:3000  admin / rag-demo-grafana (change it in docker-compose.yml), folder "RBI RAG"
```
Prometheus scrapes `host.docker.internal:8000/metrics` (Docker Desktop on Windows has that name; the compose file maps it on Linux). Dashboards (`monitoring/grafana/dashboards/`, built by `monitoring/grafana/build_dashboards.py`, with a bank filter):
- **Overview**: requests, p95 latency, 5xx share, cache hit rate, cost today, open breakers, outcomes, 429s.
- **Quality**: latest eval scores for both sets, days since the last run, thumbs-up rate, faithfulness of sampled answers, "I don't know" share, guardrail blocks and rewrites.
- **Retrieval**: retrieval stage latencies, best chunk score, refusals by reason, agent tools, corrective retries and verdicts, citations, caches, SQL and graph latency.
- **Models and cost**: cost today and per question, cost per hour by bank and by model, tokens, LLM calls, latency and fallbacks, who wrote the answer.
- **Reliability**: breaker states and changes, dependency failures, stage errors, degraded answers, gateway refusals, process memory and CPU.

Alert rules (`monitoring/prometheus/alerts.yml`, thresholds to tune): app down, 5xx share over 5%, p95 latency over 8 s, breaker open, model fallback spike, dependency failures, cost today over USD 5 (and USD 2 per bank, example budgets), unpriced model, sampled faithfulness under 0.7, thumbs-down over 30%, injection or abuse spike, no eval run in 7 days. They show in Prometheus and Grafana; sending them on (mail, Slack) needs an Alertmanager, phase 7.

### Run it (Windows, VS Code)

```powershell
python -m pip install -r requirements.txt          # adds prometheus-client
uvicorn app.api.main:app --port 8000               # then http://localhost:8000/metrics
python scripts/eval_answers.py --set holdout       # first eval run = the baseline
docker compose up -d prometheus grafana            # optional, needs Docker Desktop
```
Unzip over your app folder, keeping `.env` and `synthetic-rbi`. No rebuild of the index is needed. New optional `.env` lines are in `.env.example` under "phase 6"; the defaults work. With a Groq key, also run `python -m pip install ragas langchain-groq` and the eval uses ragas as judge. The embedded Qdrant can only be opened by one process, so stop uvicorn before running the eval (with Qdrant Cloud both can run).

### What ran where (phase 6)

| part | here | on your machine |
|---|---|---|
| tests | 153 pass + 1 skip with Postgres 16 and Redis 7 running here (23 new) | `python -m pytest -q tests` |
| offline eval | both sets, numbers above; a second run gave the same scores, and `--floor answer_correctness=0.8` failed it with exit code 1 as intended | same |
| ragas judge | not run against a real model (no key). The ragas 0.4 code path ran end to end with a fake LangChain judge (a test does this) | needs ragas, langchain-groq and `GROQ_API_KEY` |
| Prometheus | Prometheus 3.5 really ran here and scraped the app (target up); all 13 alert rules loaded and evaluate; all 63 dashboard queries run without error (39 had data from a test load of 33 requests: logins, chats, 429s, feedback, an injection attempt) | `docker compose up -d prometheus` |
| Grafana | could not be downloaded here. Dashboards were checked by building them, checking layout and data source, and running every query on the real Prometheus; Grafana itself never loaded them | `docker compose up -d grafana` |
| cost | fake provider with priced tokens (tests); no real Groq or Gemini call, so no real token counts | needs a key |

## What phase 5 adds

```
request ─> gateway: request id · size limit (413) · JWT (401) · rate limits per user, tenant, login IP (429)
  │
  ├─ input guard: PII masked · prompt injection · abuse · off-topic ─(blocked: refusal, audited)
  │        the masked question is all that later steps see: LLM, cache key, traces, audit log
  ├─ memory ─> answer cache ─(hit: same tenant + role + access + version scope + question)──> answer
  │                 └─(miss)─> route ─> graph · documents · sql ─> synthesize
  │                                       │          │       │
  │              Neo4j breaker ───────────┘          │       └── Postgres breaker (no silent switch to SQLite)
  │              (falls back to the in-memory graph)  ├── Qdrant breaker (documents marked unavailable)
  │                                                   ├── context guard: drops passages carrying instructions
  │                                                   └── model router: Groq ─> Gemini ─> extractive
  │                                                        (timeouts, retries with backoff, breaker per provider)
  ├─ output guard: citations checked · every sentence grounded in its sources · PII masked
  └─ cache store (only answers that needed no fallback) ─> response with guardrails, cache, models, degraded
```

### Guardrails and PII

- **PII masking** (`app/safety/pii.py`, rule-based): PAN, Aadhaar, card numbers (Luhn check), Indian phone numbers, account numbers (after "a/c" or "account", bank-style ids like `TRNG010000000001`, any bare run of 9 to 18 digits), email and UPI handles. Matches become placeholders such as `[PAN]`. It runs on the question before anything else, on every prompt in the model router (so no caller can send a PAN to a provider), on every trace preview, error and note, on every audit field, and on answers, where the last 4 characters of account, card and phone numbers are kept (`[ACCOUNT ending 0001]`). Values the database already masks (`XXXXX8020X`) and circular references, amounts, dates and percentages are left alone: a scan of all 2,067 indexed chunks found no match. Names and addresses are not detected (that needs an NER model); the SQL tool already keeps those columns from roles that may not see them. A bare 10-digit amount written without commas would be masked as a number.
- **Input guard** (`app/safety/guardrails.py`): prompt injection is scored from weighted patterns (override or reveal instructions, role hijack, chat-template tokens, attempts to change tenant, role or clearance or to turn filters off, SQL injection, long encoded blobs) and blocked at 0.8. Abuse is blocked. Off-topic questions are blocked only when they have an off-topic cue (poem, recipe, cricket score, write code) and no banking word at all, so an unusual banking question is never blocked. A blocked question gets a short refusal, a `guardrails.input` stage with status `blocked`, and a `guardrail_block` audit entry; nothing else runs.
- **Context guard**: a retrieved passage that scores as an injection is dropped before the model sees it, so text planted in a document can't steer the answer.
- **Output guard**: citations to passages that don't exist are removed. Each answer sentence must be supported by the passages it cites (by all the evidence if it cites none): 60% of its content words must appear there, and every figure in it must appear there exactly. With `GROUNDING_ACTION=rewrite` unsupported sentences are dropped and the answer is refused if none is left (`refuse` refuses on any, `flag` only notes it). A refusal is audited.

### Gateway, cache, model fallback and breakers

- **Gateway** (`app/gateway/`, one ASGI middleware): `X-Request-ID` (yours if valid, else new; on the trace header and audit entries), 413 over `MAX_BODY_BYTES`, the JWT checked before the route runs (401), then token buckets: per user (30/min, burst 10), per tenant shared by its users (120/min, burst 40) and per client IP for login (10/min, burst 5). Over a limit: 429 with `Retry-After`, `X-RateLimit-*` headers and a JSON body naming the limit. In Redis the bucket is one Lua script, so several API processes share it exactly; without Redis it is in memory.
- **Cache** (`app/cache.py`): answers keyed by kind, tenant, role, clearance, readable topics, version scope, as-of date, top k, forced routes, index fingerprint, corpus date, answer model and the normalised question (after memory turned a follow-up into a standalone question). Another bank or role is a different key, so a cached answer can't cross. Answers that used a fallback, or that the output guard refused, are not stored. Query embeddings are cached too. Redis when `REDIS_URL` answers, else memory; a Redis failure falls back to memory for that call (`cache.fallback` on the trace). Re-ingesting changes the fingerprint, so old answers stop matching.
- **Model routing** (`app/llm/`): every LLM call (answers, routing, grading, rewriting, follow-ups, SQL, synthesis) goes through one router: Groq, then Gemini (`GEMINI_API_KEY`), with the main model for answers and the fast model for the small calls. If both fail, each caller uses its offline path (extractive answer, rule router, lexical grader). The chat page shows which model answered.
- **Timeouts, retries, breakers** (`app/resilience.py`): timeouts on every client (`LLM_TIMEOUT_S`, `QDRANT_TIMEOUT_S`, Postgres `connect_timeout` and `statement_timeout`, Neo4j, `REDIS_TIMEOUT_S`). Timeouts, connection errors, 429 and 5xx are retried with exponential backoff and jitter (honouring `Retry-After`); 400/401/403/404 are not. One circuit breaker each for `groq`, `gemini`, `qdrant`, `postgres`, `graph` and `redis`: 5 failures in a row open it, calls then fail at once for 30 s, then one trial call closes or reopens it. A bad SQL query is the query's fault and never opens the Postgres breaker. When a dependency is down the turn still answers from the other tools and is marked `degraded`: no documents ("search unavailable"), no bank data (Postgres is never swapped for SQLite here, because SQLite has no row-level security), or the in-memory graph instead of Neo4j. `/api/ask` gives 503 naming the dependency.
- **Tracing**: every guardrail decision, cache hit, miss, store or skip, model try and fallback, retry, backoff, breaker state change and rejected call is a traced stage with its reason (`guardrails.*`, `cache.*`, `llm.<provider>`, `llm.fallback`, `dep.<name>.*`, `breaker.<name>`), and the gateway's decision is a `gateway` stage on each request's trace. `/api/health` lists the breakers, cache stats, rate limits and models.

### Phase 5 results

130 tests pass (`python3 -m pytest -q tests`, 1 skipped as before), 46 of them new, with Postgres and a real Redis 7 server in the sandbox. They cover:

- 12 injection attacks blocked (override, reveal prompt, role hijack, chat-template tokens, tenant and role changes, filter bypass, SQL injection); abuse and off-topic blocked; banking questions that use words like "instructions" or "write" allowed
- PII masked in the prompt the model gets, in the trace, in the audit log and in the answer
- a made-up figure refused, an unsupported sentence removed, a citation to a passage that doesn't exist removed, an ungrounded LLM answer refused and audited end to end
- 429 per user (another user of the same bank still served), per tenant (another bank still served) and per login IP; 413, 401 and the request id; a Redis token bucket shared by two limiter instances
- cache hits for the same principal; a miss for another bank and another role on a question whose answer cites the first bank's internal policy; degraded answers not cached; the Redis cache for answers and embeddings; Redis down falling back to memory
- Groq timing out, then Gemini answering; both failing, then the extractive answer; a 429 retried and a 401 not; a breaker opening, failing fast, half-opening, reopening and closing; an open Groq breaker skipping straight to Gemini; Qdrant down (chat marked unavailable, `/api/ask` 503); Postgres down (refused as unavailable, breaker open) while bad SQL leaves it closed; Neo4j down falling back to the in-memory graph

| Check | Result |
|---|---|
| Retrieval eval (128 questions, `scripts/eval_retrieval.py`) | unchanged: right document first 0.953, all sources in top 6 0.888, in-force first 1.00, no-answer refused 1.00 |
| Agent eval (`scripts/eval_agent.py`) | unchanged: routing 128/128 and 30/30 held out, documents first 0.953, all@6 0.897, graph 18/18, SQL 17/17 on Postgres, follow-up 3/3 |
| Input guard on the 128 test questions and 30 held-out ones | 0 blocked, 0 PII matches |
| Output guard on the agent's 128 answers | 107 passed, 21 skipped (refusals), 0 rewritten or refused. The first run rewrote one extractive table answer (Q108) because citations after a table row were split from their text; fixed |
| Cache, measured once through the API with Redis | the same question: 648 ms, then 10 ms from the cache |

The 12 attack strings were written together with the rules, so they show the rules work, not how many new attacks they catch; a rule-based guard misses rephrased attacks a model-based classifier would catch. The grounding check is lexical: it catches made-up figures and claims with no support in the passages, not a wrong conclusion drawn from the right words. No Groq or Gemini key was available, so every model call in the tests went to fake providers that fail on demand; the real Groq and Gemini clients were not called.

## What phase 4 adds

```
POST /api/chat {question, conversation_id}       principal from the JWT, never from the body
  │
  START ─> memory ─> route ──┬─> graph ───────────────────────────────┐   tools run in this order,
                             ├─> documents_retrieve ──(fast path)──┐   │   each one can use the
                             │      ^           └─> documents_grade │   │   earlier ones' results
                             │      │                 │      │      v   │
                             │      └─ documents_rewrite <─┘  └─> documents_finish
                             ├─> sql ─────────────────────────────────┤
                             └─────────────────────────────> synthesize ─> save ─> END
```

Each box is a LangGraph node and a traced stage (`agent.memory`, `agent.route`, `agent.graph`, `agent.documents.retrieve` with its attempt number, `agent.documents.grade`, `agent.documents.rewrite`, `agent.sql`, `agent.synthesize`), so the trace of an answer shows the plan, every retrieval attempt with its grades and rewrite, the graph query and the SQL. The chat page shows the route, the attempts and the sources of every answer.

### What each route does

| Route | Used for | How |
|---|---|---|
| `documents` | the text of the circulars and the bank's internal policies | the phase 3 pipeline (one Qdrant filter for tenant, topic, clearance, document ACL and version on every query, hybrid search, rerank), inside the corrective loop below |
| `graph` | what a circular repeals or supersedes, what replaced it, its amendments, which bank a penalty press release names, a rule's value today / earlier / from a future date, whether a rule applies to NBFCs, UCBs, SFBs or payments banks | queries on the knowledge graph; every query filters on the same access fields as the documents |
| `sql` | counts and rows of the user's own bank: open fraud alerts, flagged digital-loan credits, overdue KYC, CTR candidates, old complaints, overdue returns, customer/loan/account/card counts | parameterized templates (an LLM writes SQL only when a key is set and no template fits), validated, rewritten to the user's tenant and run read-only |

A question can take several routes. "Which tenant was penalised in Press Release: 2025-26/SYN-0219, and how many open fraud alerts does that tenant have?" runs graph (the press release names Tarangini Bank), documents (the press release itself) and SQL (the alert count), and if the user works at another bank, the SQL step says it can only query their own bank's data instead of running. "List customers whose high-risk KYC is overdue as per the interval in force" takes the 18-month interval from the graph's rule in force and passes it to the query as a parameter, so the count follows the circular and not a hard-coded number.

**Router.** `ROUTER=auto` uses an LLM router (Groq, JSON output) when `GROQ_API_KEY` is set and a rule router otherwise. The rule router is a set of cue patterns (data questions, supersession and amendment, penalties, entity types, value history) and is also the fallback when the LLM call fails or returns an invalid route. **Fast path:** a documents-only question that names a circular, or a short single question, skips the grader when its first retrieval is confident (named circular, or top rerank score at least `FAST_PATH_SCORE`); otherwise it goes through the full loop.

**Corrective retrieval (CRAG).** Every retrieved chunk gets a grade: without a key the lexical grader (IDF-weighted share of the question's content words and word pairs found in the chunk), with a key the LLM. The verdict is `correct` (a chunk at least `CRAG_GOOD`), `incorrect` (best below `CRAG_BAD`, or retrieval refused for low relevance) or `ambiguous`. If it isn't correct the query is rewritten and retrieval runs again, at most `CRAG_MAX_RETRIES` (2) more times: first keywords with abbreviations spelled out plus the rule the graph matches and the reference number of the circular that sets it (which turns on the exact-ID lookup), then the topic's name and its in-force Master Direction. The loop also stops when a rewrite brings back the same chunks, or when the refusal is final (unknown reference number, a circular the role may not read). The best attempt is used, and chunks graded irrelevant are dropped before generation.

**Memory.** Conversations are kept by LangGraph's checkpointer under `<tenant>:<user>:<conversation_id>`, built on the server from the token, so one user can't read or continue another's conversation even with the same id. A follow-up ("And for longer loans?", "Will that change?", "What about for NBFCs?") is rewritten into a standalone question from the earlier turns before routing: by the LLM when a key is set, otherwise by rules (replace the pronoun with the previous subject, swap the previous qualifier for the new one, add the previous turn's topic). The page shows the rewritten question.

### The knowledge graph

```
(:Circular)-[:SUPERSEDES {repealed}]->(:Circular)     repeal lists (repealed: true) and other replacements, e.g. FAQs
(:Circular)-[:AMENDS]->(:Circular)
(:Circular)-[:MENTIONS]->(:Circular)                  reference numbers found in the text
(:Circular)-[:ABOUT]->(:Topic)                        18 topics
(:Circular)-[:SETS {value, stage, paragraph, effective_date, status}]->(:Rule)    the facts timeline
(:Circular)-[:APPLIES_TO]->(:EntityType)              SCB, SFB, UCB, NBFC, PB
(:Rule)-[:APPLIES_TO]->(:EntityType)                  via the circular that sets it
(:Circular)-[:PENALISES]->(:Tenant)                   monetary-penalty press releases
(:Rule {tenant_id})                                   each bank's internal thresholds, set by its own documents
```

296 nodes (140 circulars: 127 shared and 13 internal; 127 rules: 109 from the facts timeline and 18 internal ones of the 6 banks; 18 topics; 5 entity types; 6 tenants) and 2,451 edges, built by `scripts/build_graph.py` from the catalogs, `docs/facts_timeline.csv`, the reference-number mentions and the ingest registry (for the access fields). Every Circular node carries the same `tenant_id`, `topic`, `min_clearance`, `acl_roles` and `is_latest` as its chunks, and every query filters on them, in Cypher (`kg.CYPHER_ACL`) and in the in-memory backend, so Vedaksha's internal Rs 7 lakh threshold never reaches a Tarangini user, and a fraud rule never reaches branch staff. A rule's value is returned only if the user may read the circular that set it. In force, earlier, issued-not-yet-effective and draft values are told apart.

`GRAPH_BACKEND=auto` uses Neo4j when `NEO4J_URI` is set and reachable, and the in-memory graph otherwise (same queries, loaded from `data/kg.json`, rebuilt automatically after a new ingestion).

### The SQL tool: read-only and tenant-safe

No SQL reaches the database without `sql_tool.validate()`, which works on the parsed query (sqlglot), not the text:

1. exactly one statement, a SELECT (or UNION of SELECTs, CTEs allowed); no INSERT, UPDATE, DELETE, MERGE, DDL, COPY, SET, transaction control, SELECT INTO or FOR UPDATE, also inside a CTE
2. only allow-listed functions (count, sum, coalesce, ...): `pg_sleep`, `set_config`, `current_setting`, `dblink` and the rest are rejected
3. only the `bank` schema's tables and views on the allow list; no `pg_catalog` or `information_schema`
4. role limits: `SUPER_ADMIN` gets no customer data (as the roles table says); the audit log and user table only for auditors and compliance officers; fraud alerts only for roles that may read the FRM topic; customer PII (names, dates of birth, PAN and Aadhaar tokens, phone, email, address, account and card numbers, counterparties, narrations) only for roles that serve customers, and `SELECT *` on a table with PII counts as selecting it. Auditors and IT security get counts and ids.
5. a literal `tenant_id` or tenant code other than the user's is rejected
6. every table with a `tenant_id` is rewritten to `(SELECT * FROM t WHERE tenant_id = <user's tenant>) AS t`, and a row limit is added

Then, on Postgres, it runs as the app's own login role `rag_app` (made by `scripts/setup_db.py`: no superuser, no BYPASSRLS, member of `app_reader`, which has SELECT only), in a read-only transaction with a statement timeout, after `set_config('app.tenant_id', ...)`, so the schema's row-level security applies too. The app refuses to connect as a superuser or BYPASSRLS role, because those ignore row-level security. Without Postgres it runs on SQLite (`data/bank.sqlite`, built from the same seed CSVs with the same views), opened read-only; there the rewrite in step 6 is the isolation. The tenant always comes from the verified principal.

### Phase 4 results

84 tests pass (`python3 -m pytest -q tests`, 1 skipped as in phase 3), 47 of them new. That run had Postgres (`DATABASE_URL` and `ADMIN_DATABASE_URL` set); without it, the 5 Postgres-only tests are skipped and the SQL tests run on SQLite. They include:
- the validator rejects 20 kinds of write, multi-statement, function, catalog and cross-tenant queries, and the PII and table rules per role
- for every tenant, queries over customers, accounts, transactions and loans (also a join with no tenant condition at all) return only that tenant's rows, on SQLite and on Postgres
- on Postgres, SQL that skipped the validator still can't write (read-only transaction, SELECT-only role) or leave the tenant (row-level security), and a superuser connection is refused
- all 18 supersession questions: the graph's repeal list equals the expected reference numbers
- internal thresholds and restricted rules in the graph per tenant and role (own bank only, document ACL respected)
- CRAG: retries up to the cap with a new query each time and every attempt in the trace; a cap of 0 means one attempt; it stops when a rewrite brings back the same chunks, doesn't retry a final refusal, and picks a later attempt when that one is better
- the follow-up conversation of Q127 (plus "What about for NBFCs?"), and another user with the same conversation id starts fresh
- the penalty question for the named bank (graph + documents + SQL) and for another bank (SQL refused)
- `/api/chat` end to end: login, routes, graph citations, follow-up, history, trace spans with tenant and role

`python3 scripts/eval_agent.py` (offline: rule router, lexical grader and reranker, hash embedder, extractive answers):

| check | result |
|---|---|
| routing on the 128 test questions (required tools in the plan, nothing unexpected) | 128/128, every category |
| routing on 30 new questions in `tests/data/routing_holdout.jsonl` | 27/30 before the router saw them, 30/30 after three fixes |
| document retrieval through the agent vs phase 3 (system principal) | recall@1 0.953 = 0.953, all expected docs in top 6 0.897 vs 0.888, MRR 0.977 = 0.977, in-force first 1.0, no-answer refused 20/20, 0 false refusals |
| graph, supersession questions | 18/18 exact repeal lists |
| SQL counts against a direct query (penalty alerts for 5 banks, flagged credits and overdue KYC for all 6) | 17/17, and 5/5 penalty questions refused for a user of another bank (Postgres; same on SQLite) |
| follow-up Q127, three turns | 3/3 (1 day, 3 days, 5 days from 2027-04-01) |
| CRAG | the lexical grader retried 35 of 128 questions; only once was a rewrite's result better and used. Median 212 ms per question. |

Read these with care: the router's cue patterns were written while looking at the 128 questions, so 128/128 is optimistic. The held-out 27/30 is the fairer number, and those 30 are now tuned on too, so write new questions before quoting a routing score. Retrieval here is already strong, so the corrective loop mostly costs time on this corpus; it should matter more with bge-small and paraphrased questions, and the LLM grader is stricter than the lexical one. Check `CRAG_GOOD` on your machine before relying on it.

## What phase 3 adds

```
login ──bcrypt──> JWT (sub, tenant_id, role, exp)        every request: verify token, look the user up again
question + Principal(tenant, role, clearance, topics) + VersionSpec(current | as_of | all)
   └─> one Qdrant filter, sent with EVERY query (dense, BM25, exact-ID lookup, title-page scroll):
         tenant_id     in {shared, my tenant}            tenant isolation
         topic         in my readable topics             tenant_document_acl (tenant, role, topic)
         min_clearance <= my role's clearance            RBAC: restricted tier = 4
         acl_roles     contains my role or "*"           per-document ACL (internal documents)
         is_latest     = true                            older file revisions kept for audit only
         status not superseded/withdrawn                 or, for as_of D: valid_from <= D < valid_to
   └─> phase 2 pipeline (fusion, rerank, gate) ─> answer + citations ─> audit log entry
```

- **Tenants and documents.** The 127 RBI documents are shared (`tenant_id: "shared"`). Each of the 6 fictional tenants in the Postgres seed also has its own internal documents in `tenant_docs/` (made by `scripts/make_tenant_docs.py`, every page marked "SYNTHETIC INTERNAL DOCUMENT - fictional"): a KYC and high-value cash policy (general tier) and a fraud response playbook (restricted). Tarangini Bank also has the 2025 version of its policy, superseded by the 2026 one. The documents ask the same questions with different answers per bank (thresholds, hours, code words), so a leak would show.
- **Roles and ACLs, from the same data as Postgres.** `app/security/directory.py` reads `roles.csv` (clearance 1 to 5), `tenants.csv`, `app_users.csv` and `tenant_document_acl.csv` from `../synthetic-rbi/sql/data`, so the app and the database agree. The ACL table already encodes which topics apply to which kind of entity (no NBFC topic for a bank, for example). Restricted documents (fraud, cyber security, outsourcing) need clearance 4, which matches the ACL rows: no role below 4 can read them. The internal fraud playbook also has its own document ACL (compliance, risk, audit), so a Principal Officer, who may read the fraud topic, still can't read it. `SUPER_ADMIN` reads nothing, as the roles table describes.
- **Filters inside retrieval, never after ranking.** `app/security/policy.py` builds the filter; `store.build_filter` puts it under every query, and callers can only narrow it. A chunk the user may not read never becomes a candidate, so it can't reach the reranker, the prompt, the response or the trace. Reference numbers are checked too: naming a restricted circular gets "not available to your role", and "only mentioned in ..." lists only documents the user may read. In server mode `tenant_id` is a Qdrant tenant index (`is_tenant=True`) and every filter field has a payload index.
- **Login.** `POST /api/auth/login` checks a bcrypt hash and returns an HS256 JWT signed with `JWT_SECRET` (with `iss`, `aud`, `exp`, `jti`). Every request verifies the token and looks the user up again, so the tenant and role always come from the directory, and a deactivated user or a changed role stops working at once. The demo accounts are real rows of `app_users.csv`; only bcrypt hashes are stored (`data/auth_users.json`).
- **Hard versioning.** Every chunk carries its validity window: `valid_from_day` (issue date) and `valid_to_day` (the date its replacement took effect). `VERSION_MODE=auto` (the default) retrieves only documents in force, and widens on purpose in three cases: the question asks about history ("original", "earlier", "previously", "superseded", ...) -> all versions; it names an old circular by number -> all versions; it says "as of <past date>" -> that date. The API also takes `version` (`current`, `all`) and `as_of` (a date) per request, and `VERSION_MODE=current` turns the widening off. As of a date, a superseded circular counts until its replacement took effect, a later document doesn't exist yet, and each citation's status is shown as it was on that date. Drafts and issued-but-not-yet-effective circulars stay retrievable, labelled as such. Naming a superseded circular in `current` mode says which circular replaced it and when.
- **SHA-256 hashing and file revisions.** Ingestion is incremental. Each file's SHA-256 is compared with `data/doc_registry.json`: an unchanged file is skipped, a file identical to another document's file is reported as a duplicate and skipped, and a changed file becomes revision r+1. Its chunks are upserted, chunks whose `chunk_sha256` didn't change reuse their vectors, and the old revision's points get `is_latest=false` (kept for audit, never retrieved). If only the catalog changed (a circular was just superseded), the payload is updated in place without re-embedding. Documents removed from the catalogs are deleted. A re-run on an unchanged corpus takes about 4 seconds.
- **Audit log and traces.** Every query writes an entry to `data/audit_log.jsonl`: user, tenant, role, question (and its SHA-256), version scope, the doc_ids returned and cited, refusal reason and trace id. Logins, failed logins and denied access are logged too. Every trace span now carries `tenant_id`, `role` and `user_id`. Auditors and compliance officers can read their own tenant's audit log (`GET /api/audit`) and open any trace of their tenant; other users only their own traces.
- **Chat page.** Log in (the page lists the demo users), see your name, bank, role and clearance in the header, pick the version scope or an as-of date, and see which citations are your bank's internal documents and which versions are superseded.

### Demo logins

All demo accounts use the password **`Demo@2026`** (set `DEMO_PASSWORD` and run `python3 scripts/seed_users.py` to change it). Log in with the username or the email from `app_users.csv`. These are fictional people of fictional banks, for the demo only.

| username | bank | role | sees |
|---|---|---|---|
| `trnge1000` | TRNG Tarangini Bank | COMPLIANCE_OFFICER | everything for a bank, incl. restricted, plus TRNG's internal documents |
| `trnge1015` | TRNG | RISK_ANALYST | fraud and cyber, KYC, CIC, DL, UPI, PPI; the TRNG fraud playbook |
| `trnge1019` | TRNG | PRINCIPAL_OFFICER | KYC, fraud, PA and PPI topics, but not the fraud playbook (document ACL) |
| `trnge1012` | TRNG | CREDIT_MANAGER | lending topics only, no restricted documents |
| `trnge1003` | TRNG | BRANCH_OPS | general customer topics, the TRNG KYC policy, nothing restricted |
| `trnge1002` | TRNG | AUDITOR | all a bank's topics, the TRNG audit log and traces |
| `trnge1001` | TRNG | SUPER_ADMIN | no documents (by design) |
| `vdkse1000`, `arnde1000`, `pgste1000` | VDKS, ARND, PGST | COMPLIANCE_OFFICER | their own bank's internal documents, never TRNG's |
| `vdkse1003`, `arnde1010`, `kstje1015`, `nlple1020` | VDKS, ARND, KSTJ, NLPL | BRANCH_OPS, BRANCH_MANAGER, RISK_ANALYST, IT_SECURITY | |

Try the same question as two banks: "What is the internal threshold for escalating a high-value cash deposit?" gives Rs 5 lakh for `trnge1000` and Rs 7 lakh for `vdkse1000`.

### Phase 3 results

The 37 tests (`python3 -m pytest -q tests`) include these checks, all passing:
- For each of the 53 (tenant, role) pairs with document access (all 60 pairs that have users, except the 6 `SUPER_ADMIN`s and the payments bank's credit manager, who have no readable topic and are refused outright), the set of points Qdrant's filter returns equals the set the Python policy allows, point by point over the whole collection, and never includes another tenant's points.
- A compliance officer of each of the 6 banks gets their own internal document first for the cash and war-room questions, and no other bank's chunk, code word or document id appears anywhere in the response.
- Every Qdrant call during a retrieval (dense, BM25, exact-ID, scroll) carries the tenant, topic, clearance, document-ACL and latest-revision conditions.
- Roles below clearance 4 never get a restricted chunk for fraud, cyber, outsourcing or war-room questions; the Principal Officer doesn't get the playbook; `SUPER_ADMIN` gets nothing; the test set's permission question returns no fraud documents for `BRANCH_OPS`.
- Superseded circulars never come back in `current` mode, even for a history question; as of 2024-01-01 the 2022 KYC Master Direction comes back and the 2025 one doesn't exist yet; on and after 2025-08-23 (the replacement date) the old one is gone.
- Re-ingesting an unchanged corpus skips every file; a byte-identical copy is caught as a duplicate; a changed file becomes revision 2 with revision 1 kept but hidden; a catalog-only change updates the payload in place.
- Login: wrong password, missing, tampered, forged-claim and expired tokens are rejected; passwords are stored only as bcrypt hashes; another bank can't open a trace; branch staff can't read the audit log; every span of a trace carries the tenant and role.

Retrieval quality on the 128 test questions (`python3 scripts/eval_retrieval.py`, hash embedder and lexical reranker, as in phase 2):

| metric | phase 2 | phase 3 (default, auto versions) | phase 3, `VERSION_MODE=current` |
|---|---|---|---|
| recall@1 | 0.953 | **0.953** | 0.916 |
| all expected docs in top 6 | 0.841 | **0.888** | 0.776 |
| MRR@10 | 0.977 | **0.977** | 0.949 |
| in-force version ranks above superseded ones | 1.000 | **1.000** | 1.000 |
| no-answer questions refused (20) | 1.000 | **1.000** | 1.000 |
| answerable questions refused | 0 | **0** | 0 |

Quality didn't drop: excluding superseded chunks from today's questions leaves more room for the second source, so "all expected docs in top 6" went up. Strict `current` mode is lower only because the 17 "what was it originally" questions then can't see the original circular, which is what that mode is for.

As a tenant user the scores are lower, as they should be: `--as 1:COMPLIANCE_OFFICER` gives recall@1 0.907 because Tarangini Bank is a bank and its ACL excludes topics like NBFC regulation. On the 101 questions whose sources that officer may read, top-1 is 96 of 101, the same as phase 2 and the system run. As `BRANCH_OPS`, 46 questions are refused, mostly restricted or lending topics, and the permission question passes (1/1). Across these runs no question returned another bank's chunk.

## Retrieval (phase 2)

```
PDF ──Docling / PyMuPDF + table finder──> lines + Markdown tables ──chunker──> chunks + metadata
                                                                        │
                                              dense vector + BM25 sparse vector ──> Qdrant
question
  ├─ exact_id   reference numbers -> that document's chunks, pinned first      (unknown number -> "I don't know")
  ├─ dense      Qdrant HNSW                       ┐
  ├─ sparse     Qdrant BM25 (IDF in Qdrant)        ├─ reciprocal rank fusion ─> rerank top 30 ─> in-force prior
  └─ exact-ID chunks                              ┘                                    │
                                                         relevance gate ─> Groq LLM ─> answer + [n] citations
```

- **Tables:** `PDF_PARSER=auto` uses [Docling](https://github.com/docling-project/docling) when it's installed (layout model + TableFormer), and otherwise PyMuPDF with its table finder. A table becomes one block of Markdown rows (`| Parameter | Prescribed value | Paragraph |`), its cell text is no longer repeated as loose lines, it stays attached to the paragraph it sits under, and a table longer than a chunk is split by rows with the header repeated. 639 of the 2,054 chunks hold a table: the summary of limits, the "how the values changed" history, the repealed-circulars list and the amendment tables.
- **Metadata on every chunk:** everything from phase 1 (`doc_id, ref_no, title, doc_type, topic, dates, page, section, paragraphs, version, status, supersedes, superseded_by, amends, amended_by, tenant_id, access_tier, applies_to, file_sha256`) plus `dept_ref`, `has_table` and `parser`.
- **Hybrid search:** a named `dense` vector (the embedder) and a named `bm25` sparse vector per point. The sparse vector holds the BM25 term-frequency part; Qdrant applies the IDF itself (`modifier=IDF`), so the IDF stays right as documents are added. Term ids are stable hashes, so there is no vocabulary file, and reference numbers are indexed whole and in parts (`rbi/2025-26/syn-038`, `syn`, `038`).
- **Reciprocal rank fusion:** `score = Σ w / (60 + rank)` over the dense, BM25 and exact-ID lists. Weights `DENSE_WEIGHT`, `SPARSE_WEIGHT`.
- **Reranker:** a cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2` through fastembed, 80 MB) rescores the top 30. Without the model download it falls back to a lexical reranker: the IDF-weighted share of the question's terms found in the passage, the share of its word pairs, and the fused rank.
- **In-force prior:** a small boost (`STATUS_PRIOR`, default 0.15) for in-force documents, a smaller one for in-force FAQs and issued-not-yet-effective ones, and a penalty for superseded and withdrawn ones. It is switched off when the question is about the past ("original", "earlier", "was", a year up to 2023, ...). It is a ranking preference, not a filter: phase 3 adds hard versioning filters.
- **Exact reference-number lookup:** any `…SYN-…` number in the question is looked up against the catalog's `ref_no`, `dept_ref` and `doc_id`. A known number pins that document's best chunks and its title page to the top. An unknown number (a circular that only appears in a repealed list, or one that doesn't exist) makes the app say it doesn't know and where the number is mentioned, instead of answering from look-alike circulars.
- **Diversity:** at most `MAX_PER_DOC` (2) chunks of one document in the top k, so the second source of a "what was it, what is it now" or cross-document question still makes it in (3 for a document named by number).
- **HNSW settings:** `m=16`, `ef_construct=200` at collection creation, `hnsw_ef=128` per query, all configurable, plus `scripts/hnsw_check.py` to measure recall against exact search for several `ef` values on a Qdrant server.
- **Tracing:** retrieval now records `retrieval.exact_id`, `retrieval.dense`, `retrieval.sparse`, `retrieval.fusion`, `retrieval.rerank` and `retrieval.relevance_gate` spans, and every retrieved chunk carries its per-stage scores (`dense`, `sparse`, `rrf`, `rerank`, `prior`) in the API response.

### Phase 2 results

`python3 scripts/eval_retrieval.py --modes dense,sparse,hybrid` on all 128 test questions, run in the build sandbox with the offline hash embedder and the lexical reranker (see "What ran where" below). Chunk ranks, a chunk counts if it comes from an expected document. `phase1` is the phase 1 pipeline on the phase 1 index, saved before phase 2 was built (`data/eval_phase1.json`).

| metric | phase 1 | phase 2 dense only | phase 2 BM25 only | phase 2 hybrid |
|---|---|---|---|---|
| recall@1 | 0.523 | 0.523 | 0.916 | **0.953** |
| recall@3 | 0.860 | 0.813 | 1.000 | **1.000** |
| recall@6 | 0.981 | 0.925 | 1.000 | **1.000** |
| all expected docs in top 6 | 0.785 | 0.720 | 0.860 | **0.841** |
| MRR@10 | 0.695 | 0.686 | 0.956 | **0.977** |
| exact-ID hit, top 1 (41 questions) | 0.976 | 0.976 | 1.000 | **1.000** |
| in-force version ranks above superseded ones (67 questions) | 0.612 | 0.597 | 1.000 | **1.000** |
| no-answer questions refused (20) | 0.100 | 0.100 | 1.000 | **1.000** |
| answerable questions refused | 0 | 0 | 0 | **0** |
| ms per question (embedded Qdrant) | | 48 | 38 | 83 |

"BM25 only" and "hybrid" both include the exact-ID lookup, the reranker and the prior; "dense only" is phase 1's retrieval on the phase 2 index (dense-only is a little worse on the new chunks; table chunks are now separate, and short ones probably score lower on cosine).

What each part does, from ablations on the hybrid run:
- Without the in-force prior (`STATUS_PRIOR=0`): recall@1 0.729, in-force first 0.687. Most of the version gain comes from the prior.
- Without the reranker (`RERANKER=none`): recall@1 0.822 and MRR 0.901, but all-in-top-6 rises to 0.888, because the reranker concentrates the top on the single best document. One more no-answer question gets through (0.95).
- No-answer refusals: 19 of 20 come from the unknown-reference rule; the gold-loan question is refused by the rerank score gate.
- With the hash embedder BM25 adds little on top of dense (`SPARSE_WEIGHT=0`: recall@1 0.944, MRR 0.967), because the hash embedder is itself a keyword model. With bge-small, a semantic model that blurs exact terms and numbers, BM25 should matter more. Check it with the eval script on your machine.

Be careful with these numbers: the prior's weights, the history cues, the per-document cap and the score gate were chosen by looking at these same 128 questions, so expect lower scores on new questions. Write a fresh set of 30 to 40 questions before you quote them. The permission question is handled by phase 3's role filters (it passes when run as `BRANCH_OPS`).

## What ran where

| Part | In the build sandbox | On your machine |
|---|---|---|
| PyMuPDF parsing + table finder | ran (all 127 PDFs) | runs |
| Docling parsing | not installed (needs torch and a Hugging Face download); the conversion code was tested on a hand-built Docling document | `pip install docling`, `PDF_PARSER=auto` picks it up |
| BM25 sparse vectors, fusion, exact-ID lookup, prior | ran | runs |
| Cross-encoder reranker | model download blocked; lexical fallback ran | `RERANKER=auto` downloads it (80 MB) |
| bge-small embeddings | model download blocked; hash embedder ran | `EMBED_BACKEND=auto` downloads it |
| HNSW tuning | not measured: embedded Qdrant always searches exactly and there was no Qdrant server | `docker compose up -d`, then `scripts/hnsw_check.py` |
| Groq answers | no key; tested with a mocked client | add `GROQ_API_KEY` |
| Login, JWT, filters, versioning, hashing, audit | ran, with embedded Qdrant | runs; on a Qdrant server the payload indexes and the tenant index are created too (not tested here, no server) |
| LangGraph supervisor, rule router, CRAG with the lexical grader, rule-based follow-up rewrite | ran | runs |
| LLM router, LLM grader, LLM query and follow-up rewrite, LLM SQL writer, LLM synthesis | no key; the router fallback was tested with a mocked client, the rest never ran | add `GROQ_API_KEY` (all fall back to the offline path if a call fails) |
| Postgres SQL tool | ran against a real PostgreSQL 16 in the sandbox: seed loaded with `scripts/setup_db.py`, `rag_app` role, row-level security, read-only transactions; all SQL tests passed on it | `docker compose up -d postgres`, then `scripts/setup_db.py` |
| SQLite SQL fallback | ran; same counts as Postgres on every template | runs with no setup |
| Phase 5 guardrails, PII masking, gateway, rate limits | ran | runs |
| Redis cache and rate limits | ran against a real Redis 7 server; tests also run on fakeredis | `docker compose up -d redis`, then `REDIS_URL=redis://localhost:6379/0` |
| Gemini backup, model routing, retries, breakers | no Groq or Gemini key: tested with fake providers that time out, return 429/401/5xx or answer; the Gemini SDK call was never made | add `GEMINI_API_KEY` (and `GROQ_API_KEY`) |
| Qdrant timeout and upsert batches (your Qdrant Cloud timeout) | embedded Qdrant only here; the setting is passed to the client in server mode | `QDRANT_TIMEOUT_S=120`, `QDRANT_UPSERT_BATCH=64` (the defaults) |
| Neo4j graph | not run: the Neo4j download is blocked here and there is no Docker daemon. The loader and the Cypher queries are written but untested; every graph result here came from the in-memory backend | `docker compose up -d neo4j`, then `scripts/build_graph.py` |

## Setup

Python 3.10 or newer.

```bash
cd rag-app
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r requirements.txt
cp .env.example .env        # then put your key in GROQ_API_KEY, and a long random JWT_SECRET
```

Get a free Groq key at https://console.groq.com/keys. Check the model list there and set `GROQ_MODEL` if `llama-3.3-70b-versatile` isn't offered any more. For the phase 5 backup model, get a Gemini key at https://aistudio.google.com/apikey and set `GEMINI_API_KEY` (check the model list there for `GEMINI_MODEL`). Both are optional: with neither, the extractive answer runs.

### Upgrading from phase 4

Unzip `rag-app-phase5.zip` over the app folder, keeping your `.env` and the `synthetic-rbi` folder, then `python -m pip install -r requirements.txt` (adds `redis`, `google-genai` and `fakeredis`). No index rebuild is needed. Nothing new is required in `.env`; these lines are optional:

```
GEMINI_API_KEY=your-gemini-key        # the backup model
REDIS_URL=redis://localhost:6379/0    # shared cache and rate limits (docker compose up -d redis)
QDRANT_TIMEOUT_S=120                  # Qdrant Cloud: already the default
QDRANT_UPSERT_BATCH=64                # already the default
```

Every data path is still a setting (`DOCS_DIR`, `CATALOG_PATH`, `DIRECTORY_DIR`, `FACTS_PATH`, `TENANT_DOCS_DIR`, `TENANT_CATALOG_PATH`, `DATA_DIR`, `SQLITE_PATH`), and all text files are read and written as UTF-8, so Windows works without `PYTHONUTF8`.

**Qdrant Cloud:** ingestion against a cloud cluster used to time out on the first upsert (the client's default timeout is 5 s). The client now waits `QDRANT_TIMEOUT_S` (120 s), sends `QDRANT_UPSERT_BATCH` (64) points per request and retries a batch that times out 3 times with backoff. If it still times out on a slow connection, lower the batch to 32.

## Run

```bash
# 1. build the index (2 to 3 minutes with PyMuPDF tables, longer with Docling;
#    the first run downloads the embedding model, and the first question the reranker)
python3 -m app.ingestion.ingest

# 2. seed the demo logins (optional: the API does it on first use)
python3 scripts/seed_users.py

# 3. start the API and chat page
uvicorn app.api.main:app --reload --port 8000
# open http://localhost:8000 and log in, e.g. trnge1000 / Demo@2026

# later: re-run ingestion any time; only new or changed files are processed
python3 -m app.ingestion.ingest --quiet
python3 -m app.ingestion.ingest --rebuild      # start over
```

Rebuild the index after upgrading from phase 2: every chunk now carries tenant, ACL, version and revision fields (index `schema: 3` in `data/index_meta.json`), and the first run does a full build by itself. `tenant_docs/` is included; re-run `python3 scripts/make_tenant_docs.py` only if you change it (the output is byte-identical, so ingestion skips the files).

Embedded Qdrant (the default) keeps a file lock, so only one process can open `data/qdrant` at a time. Stop the API before re-running ingestion or the eval script, or use the Qdrant server below.

### Phase 4: run with Postgres and Neo4j (optional)

The agent works with no servers: SQL then runs on `data/bank.sqlite` (built from the seed CSVs on first use, or with `python3 scripts/setup_db.py --sqlite`) and the graph in memory. To use the real stores:

```bash
docker compose up -d postgres neo4j
# Postgres: create the database, load the schema with row-level security, make the app's login role
python3 scripts/setup_db.py --admin-url postgresql://postgres:postgres@localhost:5432/postgres
# it prints DATABASE_URL=postgresql://rag_app:...@localhost:5432/ragbank; put it in .env
# (pick your own password with --app-password; never point DATABASE_URL at the postgres superuser:
#  the app refuses, because a superuser ignores row-level security)

# Neo4j: put NEO4J_URI=bolt://localhost:7687, NEO4J_USER=neo4j, NEO4J_PASSWORD=<the one in docker-compose.yml> in .env
python3 scripts/build_graph.py            # writes data/kg.json and loads it into Neo4j
python3 scripts/build_graph.py --stats

# check what the API is using
curl -s localhost:8000/api/health | python3 -m json.tool    # "agent": router, llm, graph backend, sql backend
```

Without Docker, any Postgres 14+ works the same way (`psql` must be on the PATH for `setup_db.py`). Run `scripts/eval_agent.py` and the tests again after switching: the SQL tests then run on Postgres too.

Try these on the chat page (log in as `trnge1000`):

- "Which earlier instructions were repealed by RBI/2025-26/SYN-038?" (graph, then documents)
- "Which tenant was penalised in Press Release: 2025-26/SYN-0219, and how many open fraud alerts does that tenant have in the database?" (graph, documents, SQL; then log in as `vdkse1000` and ask again: the SQL step is refused)
- "List customers whose high-risk KYC is overdue as per the periodic updation interval in force." (SQL with the interval from the graph; as `trnge1002`, the auditor, names are hidden)
- "What is the cooling-off period for digital loans up to one year?", then "And for longer loans?", "Will that change?", "What about for NBFCs?" (memory)

### Real Qdrant server (optional)

```bash
docker compose up -d                       # Qdrant on localhost:6333, dashboard at /dashboard
echo "QDRANT_URL=http://localhost:6333" >> .env
python3 -m app.ingestion.ingest
```

### Tuning HNSW

Embedded mode always searches exactly, so HNSW only matters on a Qdrant server. Qdrant also skips the graph for small segments: it builds HNSW above `QDRANT_INDEXING_THRESHOLD` KB (default 20,000) and searches exactly below `HNSW_FULL_SCAN_THRESHOLD` KB (default 10,000). 2,054 chunks of bge-small (384 dims) are about 3 MB, so at this size Qdrant searches exactly and the settings only start to matter once tenant data grows. To see the trade-off now:

```bash
docker compose up -d
echo "QDRANT_URL=http://localhost:6333" >> .env
QDRANT_INDEXING_THRESHOLD=1 HNSW_FULL_SCAN_THRESHOLD=1 python3 -m app.ingestion.ingest
python3 scripts/hnsw_check.py --ef 8,16,32,64,128,256    # recall vs exact search, median latency per ef
```

Pick the smallest `HNSW_EF` that keeps recall at or near 1.0. `HNSW_M` (graph links per node, more = better recall, more memory) and `HNSW_EF_CONSTRUCT` (build-time search width) change the graph itself, so re-ingest after changing them.

## API

| Method | Path | What it does |
|---|---|---|
| `POST` | `/api/auth/login` | `{"username": "trnge1000", "password": "..."}` returns `access_token` (JWT), `expires_in`, `user` (tenant, role, clearance, readable topics) |
| `GET` | `/api/me` | the logged-in user |
| `POST` | `/api/ask` | needs `Authorization: Bearer <token>`. `{"question": "...", "top_k": 6, "mode": "hybrid", "version": "auto", "as_of": "2024-01-01"}` returns `answer`, `knows`, `citations[]` (with status on the as-of date, `private`, `superseded_by_ref`), `retrieved[]` (with `tenant_id`, `revision`, per-stage `scores`), `retrieval` (mode, reranker, refused, reason, reference numbers, `version`), `user`, `trace_id`, `latency_ms` |
| `POST` | `/api/chat` | phase 4 agent, needs the token. `{"question": "...", "conversation_id": "abc123", "version": "auto", "as_of": null, "top_k": 6}` returns `answer`, `knows`, `citations[]` (`source`: `documents` or `graph`), `plan` (routes, fast, source, reasons), `memory` (follow_up, resolved), `resolved_question`, `crag` (attempts with query, verdict, best grade, grader, rewrite; chosen attempt), `graph` (intent, facts, docs, backend), `sql` (template, backend, validated queries with row counts, facts, or the refusal), `retrieval`, `retrieved[]`, `trace_id`, `latency_ms` |
| `GET` | `/api/chat/{conversation_id}` | your turns in that conversation (resolved question, routes, answer, cited doc_ids) |
| `GET` | `/api/trace/{trace_id}` | all spans of one request: your own, or any of your tenant's if you are an auditor or compliance officer |
| `GET` | `/api/audit?limit=100` | your tenant's audit log (auditors and compliance officers) |
| `GET` | `/api/auth/demo-users` | the demo logins (names, banks, roles; no passwords) |
| `GET` | `/api/health` | index info and counts, active backends, retrieval settings, and (phase 5) `safety`: guardrail settings, models in order, breaker states, cache backend and hit/miss counts, rate limits (no login, no document ids) |
| `GET` | `/metrics` | phase 6: Prometheus text format (no login; `METRICS_TOKEN` set -> `Authorization: Bearer <token>`) |
| `GET` | `/api/costs?days=30&group_by=day` | phase 6: your bank's LLM cost, total and by `day`, `user`, `role`, `endpoint` or `model` (SUPER_ADMIN, AUDITOR, COMPLIANCE_OFFICER) |
| `GET` | `/api/costs/queries?limit=50&user_id=` | phase 6: your bank's latest questions with tokens, cost and models (same roles) |
| `POST` | `/api/feedback` | phase 6: `{"trace_id": "...", "rating": "up" or "down", "comment": "..."}` on one of your own answers |
| `GET` | `/api/feedback?days=30` | phase 6: your bank's votes, up-rate by day (same roles) |
| `GET` | `/api/quality/samples?text=false` | phase 6: your bank's sampled live answers with faithfulness scores (same roles) |
| `GET` | `/` | the chat page |

```bash
TOKEN=$(curl -s localhost:8000/api/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"trnge1000","password":"Demo@2026"}' | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
curl -s localhost:8000/api/ask -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"question":"What is the due date for the Cash Transaction Report?", "as_of":"2024-01-01"}'
```

Phase 5 adds to every `/api/ask` and `/api/chat` answer: `guardrails` (`input`: allowed, reason, injection score, PII masked, notes; `output`: action `pass`/`rewrite`/`refuse`/`flag`/`skipped`, unsupported sentences, removed citations, PII masked; `context_dropped`), `cache` (hit, backend, age, stored or why not), `models` (provider and model per step, with the providers that failed first), `degraded` (fallbacks used), `request_id` and `blocked`. Gateway errors are JSON: 401 `unauthorized`, 413 `request_too_large`, 429 `rate_limited` (with `scope`, `retry_after_s`, `limit` and a `Retry-After` header), 503 `dependency_unavailable` (with `dependency`).

Phase 6 adds `cost` to every answer: `llm_calls`, `tokens_in`, `tokens_out`, `cost_usd`, `unpriced_calls`, `tokens_estimated` and `models` (per provider, model and purpose).

Refusal reasons in `retrieval.reason`: `low_relevance`, `unknown_reference`, `not_permitted` (a named circular the role may not read), `superseded_reference` (a named circular that was replaced, in `current` mode), `no_access` (the role can read nothing).

## Evaluate retrieval

```bash
python3 scripts/eval_retrieval.py                               # hybrid, all 128 questions, compared with phases 1 and 2
python3 scripts/eval_retrieval.py --as 1:COMPLIANCE_OFFICER     # as a tenant user; also counts cross-tenant chunks
python3 scripts/eval_retrieval.py --version current             # strict versions
python3 scripts/eval_retrieval.py --modes dense,sparse,hybrid   # ablation on the same index
python3 scripts/eval_retrieval.py --show 12                     # also print the hits and per-stage scores of 12 questions
python3 scripts/eval_retrieval.py --category exact_id --show 5 --answer
STATUS_PRIOR=0 python3 scripts/eval_retrieval.py                # any setting can be changed per run
python3 scripts/show_trace.py                                   # latest answer's trace as a stage table
python3 scripts/eval_agent.py                                   # phase 4: routing, agent retrieval, graph, SQL, follow-up
python3 scripts/eval_agent.py --routing-only
python3 -m pytest -q tests                                      # 85 tests (need the index; about a minute);
DATABASE_URL=... ADMIN_DATABASE_URL=... python3 -m pytest -q tests   # also the Postgres-only SQL tests
```

The metrics (recall@k, all sources in top 6, MRR@10, exact-ID hit rate, in-force first, no-answer refusals) are defined in `app/evaluation.py`. Each run is saved to `data/eval_<mode>[-role][-version].json` with every question's ranking; `data/eval_phase2.json` is the phase 2 baseline. Without `--as` the eval runs as the system principal: the shared corpus with every topic, like phase 2 (it never sees tenant documents). After switching to bge-small and the cross-encoder, run the script once and set `MIN_RERANK_SCORE` from it: the default for the cross-encoder (0.05) is an untested starting point. The tests pin the lexical reranker (`tests/conftest.py`) so they give the same ranking everywhere.

## Configuration

All settings are environment variables, read from `.env` (see `.env.example`).

| Variable | Default | Notes |
|---|---|---|
| `GROQ_API_KEY` | empty | no key means the extractive fallback answers |
| `GEN_BACKEND` | `auto` | `auto`, `groq` or `extractive` |
| `EMBED_BACKEND` | `auto` | `auto` (fastembed, else hash), `fastembed` or `hash` |
| `EMBED_MODEL` | `BAAI/bge-small-en-v1.5` | any fastembed text model |
| `QDRANT_URL` | empty | empty means embedded mode in `data/qdrant` |
| `TOP_K` | `6` | passages retrieved |
| `PDF_PARSER` | `auto` | `auto` (Docling if installed, else PyMuPDF), `docling` or `pymupdf` |
| `PDF_TABLES` | `true` | PyMuPDF only: find ruled tables and keep them as Markdown |
| `RETRIEVAL_MODE` | `hybrid` | `hybrid`, `dense` (phase 1 behaviour) or `sparse` (BM25 only, still reranked) |
| `CANDIDATES` | `40` | candidates from each of dense and BM25 before fusion |
| `RRF_K`, `DENSE_WEIGHT`, `SPARSE_WEIGHT` | `60`, `1.0`, `1.0` | reciprocal rank fusion |
| `RERANKER` | `auto` | `auto` (cross-encoder, else lexical), `cross-encoder`, `lexical` or `none` |
| `RERANK_MODEL` | `Xenova/ms-marco-MiniLM-L-6-v2` | any fastembed cross-encoder, e.g. `BAAI/bge-reranker-base` (1 GB) |
| `RERANK_TOP_N` | `30` | fused candidates sent to the reranker |
| `MIN_RERANK_SCORE` | per reranker | below this best rerank score the app says it doesn't know: 0.35 lexical (tuned), 0.05 cross-encoder (a guess) |
| `STATUS_PRIOR` | `0.15` | in-force preference added to the rerank score; `0` turns it off |
| `MAX_PER_DOC` | `2` | most chunks of one document in the top k; `0` = no cap |
| `EXACT_ID_PIN` | `true` | put a document named by its reference number first |
| `HNSW_M`, `HNSW_EF_CONSTRUCT`, `HNSW_EF` | `16`, `200`, `128` | HNSW graph and search width (server mode) |
| `HNSW_FULL_SCAN_THRESHOLD`, `QDRANT_INDEXING_THRESHOLD` | `10000`, `20000` | KB; below these Qdrant searches exactly |
| `JWT_SECRET` | empty | HS256 signing secret; empty = random per start (everyone is logged out on restart). Use 32+ random characters |
| `JWT_TTL_MIN` | `60` | token lifetime in minutes |
| `DEMO_PASSWORD` | `Demo@2026` | password `scripts/seed_users.py` gives the demo accounts (stored as bcrypt) |
| `VERSION_MODE` | `auto` | `auto` (in force, widened for history questions, named old circulars, "as of <date>"), `current` or `all` |
| `CORPUS_DATE` | `2026-12-27` | the date "in force" means; the corpus statuses are computed for it |
| `DIRECTORY_DIR` | `../synthetic-rbi/sql/data` | tenants, roles, users and the tenant/role/topic ACL |
| `TENANT_DOCS_DIR`, `TENANT_CATALOG_PATH` | `tenant_docs`, `tenant_docs/catalog.json` | tenant-private documents |
| `ROUTER` | `auto` | phase 4: `auto` (LLM router if a key is set, else rules), `llm` or `rules` |
| `CRAG_GRADER` | `auto` | `auto` (LLM if a key is set, else lexical), `llm` or `lexical` |
| `CRAG_MAX_RETRIES` | `2` | retrieval attempts after the first; `0` turns the corrective loop off |
| `CRAG_GOOD`, `CRAG_BAD` | `0.55`, `0.35` | chunk grade that counts as relevant / below which the attempt is incorrect (lexical grader; tuned on this corpus) |
| `FAST_PATH_SCORE` | `0.70` | a documents-only question whose first hit reranks this high skips grading |
| `MEMORY_TURNS` | `6` | turns kept per conversation |
| `AGENT_LLM_MODEL` | `GROQ_MODEL` | model for routing, grading and rewriting |
| `SQL_BACKEND` | `auto` | `auto` (Postgres at `DATABASE_URL` if reachable, else SQLite), `postgres` or `sqlite` |
| `DATABASE_URL` | empty | the app's own role from `scripts/setup_db.py`; a superuser or BYPASSRLS role is refused |
| `SQLITE_PATH` | `data/bank.sqlite` | the SQLite fallback, built from the seed CSVs on first use |
| `SQL_TIMEOUT_MS`, `SQL_MAX_ROWS` | `5000`, `200` | per query |
| `GRAPH_BACKEND` | `auto` | `auto` (Neo4j at `NEO4J_URI` if reachable, else in memory), `neo4j` or `memory` |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | empty, `neo4j`, empty | |
| `FACTS_PATH` | `../synthetic-rbi/docs/facts_timeline.csv` | the rules and values each circular set |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | empty, `gemini-2.5-flash` | phase 5 backup model |
| `MODEL_ORDER` | `groq,gemini` | providers tried for every LLM call; the extractive answer is always last |
| `GROQ_FAST_MODEL`, `GEMINI_FAST_MODEL` | empty | smaller model for routing, grading, rewriting and SQL; empty = the answer model (`GROQ_FAST_MODEL` also reads `AGENT_LLM_MODEL`) |
| `LLM_RETRIES`, `DEP_RETRIES` | `2`, `1` | retries on transient errors per LLM provider / for Qdrant, Postgres, Neo4j |
| `RETRY_BASE_S`, `RETRY_MAX_S` | `0.5`, `4` | backoff `base * 2^n` with jitter, capped |
| `BREAKER_FAILURES`, `BREAKER_RESET_S` | `5`, `30` | failures in a row that open a breaker; cool-down before the trial call |
| `QDRANT_TIMEOUT_S`, `QDRANT_UPSERT_BATCH` | `120`, `64` | Qdrant server client timeout (s); points per upsert request |
| `METRICS`, `METRICS_TOKEN`, `METRICS_TENANT_LABELS` | `true`, empty, `true` | phase 6: the /metrics endpoint, its bearer token, bank-code labels |
| `PRICES_PATH` | `config/model_prices.json` | model prices (USD per million tokens; shipped values are examples) |
| `OPS_DB_PATH`, `COST_TRACKING` | `data/ops.sqlite`, `true` | cost ledger, feedback and live samples |
| `COST_READER_ROLES` | `SUPER_ADMIN,AUDITOR,COMPLIANCE_OFFICER` | who may read their own bank's costs, feedback and samples |
| `REPORT_UTC_OFFSET` | `+05:30` | the day boundary for cost and feedback reports |
| `ONLINE_EVAL_SAMPLE_RATE`, `ONLINE_SAMPLE_DOWNVOTES`, `ONLINE_SAMPLES_KEEP_DAYS` | `0.2`, `true`, `30` | live answer sampling for quality scoring |
| `EVAL_JUDGE`, `EVAL_JUDGE_MODEL` | `auto`, empty | answer-eval judge: `auto`, `ragas` or `offline`; judge model (empty = GROQ_MODEL / GEMINI_MODEL) |
| `EVAL_RUNS_DIR`, `ANSWER_HOLDOUT_PATH`, `QA_TESTSET_PATH` | `data/eval_runs`, `tests/data/answer_holdout.jsonl`, empty | saved eval runs; the held-out questions; the test set (empty = next to DOCS_DIR) |
| `GUARDRAILS` | `true` | `false` turns off the injection, abuse, off-topic, context and grounding checks (PII masking stays on) |
| `INJECTION_THRESHOLD`, `BLOCK_OFF_TOPIC` | `0.8`, `true` | |
| `GROUNDING_MIN`, `GROUNDING_ACTION` | `0.6`, `rewrite` | `rewrite`, `refuse` or `flag` |
| `ANSWER_PII_MASK` | `last4` | `last4` or `full` |
| `MAX_BODY_BYTES` | `16384` | larger request bodies get 413 |
| `RATE_LIMITS` | `true` | |
| `RATE_USER_PER_MIN`, `RATE_USER_BURST` | `30`, `10` | per user |
| `RATE_TENANT_PER_MIN`, `RATE_TENANT_BURST` | `120`, `40` | per bank, shared by its users |
| `RATE_LOGIN_PER_MIN`, `RATE_LOGIN_BURST` | `10`, `5` | login attempts per client IP |
| `REDIS_URL`, `REDIS_TIMEOUT_S` | empty, `0.5` | cache and rate limits; empty or unreachable = memory (fine for one API process) |
| `CACHE`, `CACHE_TTL_S`, `EMBED_CACHE_TTL_S`, `CACHE_MAX_ITEMS` | `true`, `3600`, `86400`, `5000` | answer and embedding cache |
| `MIN_SCORE` | per backend | dense-only mode: cosine score below which the app says it doesn't know: 0.12 for hash, 0.60 for bge-small (a guess) |

The embedder used at ingestion is saved in `data/index_meta.json`, and queries always load the same one, so you can't mix vectors by accident. Re-run ingestion after changing `EMBED_BACKEND` or `EMBED_MODEL`.

### The fallbacks

- **Hash embedder** (`EMBED_BACKEND=hash`): no model download. It hashes words, reference-number tokens and word pairs into a 4,096-dimension vector weighted by IDF from the corpus. It works as a keyword retriever, so it's strong on exact terms and reference numbers and weak on paraphrases. `auto` uses it only when fastembed can't load its model.
- **Lexical reranker** (`RERANKER=lexical`): no model download. Scores each candidate by the IDF-weighted share of the question's terms in the passage and its header (60%), the share of the question's word pairs (25%) and the fused rank (15%). Good on this corpus' exact wording; it can't judge paraphrases the way a cross-encoder can.
- **PyMuPDF tables** (`PDF_PARSER=pymupdf`): PyMuPDF's `find_tables()` finds ruled tables, which is what this corpus has. Docling also handles borderless and multi-line tables.
- **Extractive generator** (`GEN_BACKEND=extractive`): picks the two sentences from the retrieved passages that overlap most with the question and cites them. It lets the full pipeline run and be tested without a key, and it's what the app falls back to when every model fails (the trace shows `llm.groq` and `llm.gemini` as error and `generate.extractive` as fallback). It doesn't reason about versions, so treat its output as "most relevant passages", not an answer.

## Code layout

```
app/
  config.py            settings from env / .env
  tracing.py           stage tracing (JSONL + optional Langfuse), tenant and role on every span
  embeddings.py        fastembed and hash embedders, BM25 sparse encoder
  store.py             Qdrant client, named dense + BM25 vectors, HNSW config, search, filter builder
  evaluation.py        retrieval metrics and the phase comparison table
  rag.py               the answer pipeline, one tracing stage per step, audit entry per query, guards and cache
  resilience.py        circuit breakers, retries with backoff, transient-error test (phase 5)
  cache.py             answer and embedding cache, Redis or memory (phase 5)
  observability/       phase 6
    metrics.py         Prometheus registry, span observer, HTTP middleware, scrape-time collectors
    costs.py           price table and the cost of one LLM call
    opsdb.py           SQLite ledger: costs per question and model, feedback, live samples
    recorder.py        record_answer(): metrics, cost ledger, online sampling, thumbs-down samples
  quality/             phase 6
    scorer.py          offline RAGAS-style scorer (figures + content words)
    ragas_judge.py     ragas with Groq or Gemini as judge
    runs.py            saved eval runs, baseline lookup, regression check
  safety/
    pii.py             PII detection and masking
    guardrails.py      input guard, context guard, output guard (citations, grounding, PII)
  gateway/
    middleware.py      request id, size limit, JWT check, rate limits (ASGI middleware)
    ratelimit.py       token buckets, Redis (Lua) or memory
  llm/
    providers.py       Groq and Gemini chat clients
    router.py          model routing and fallback, per-provider breakers, PII-masked prompts
  agent/
    supervisor.py      LangGraph graph: memory, route, graph, documents (retrieve/grade/rewrite/finish), sql,
                       synthesize, save; checkpointer memory; run() entry point; phase 5 guard hooks
    router.py          rule router + LLM router (fallback to rules), fast path, question split for SQL
    crag.py            chunk grader (lexical / LLM), verdict, query rewrites (keywords + graph, topic)
    memory.py          follow-up detection and rewrite (rules / LLM)
    kg.py              knowledge graph: builder, Neo4j and in-memory backends, access filter, graph questions
    sql_tool.py        validator and tenant rewrite (sqlglot), templates, Postgres and SQLite executors
    llm.py             the agent's LLM calls (JSON) through the model router, offline fallback everywhere
  security/
    directory.py       tenants, roles, users, tenant/role/topic ACL from the Postgres seed CSVs
    principal.py       who is asking (tenant, role, clearance, readable topics); the system principal
    policy.py          access and version rules -> one Qdrant filter; can_read; as-of parsing
    auth.py            bcrypt demo accounts, JWT issue and verify
    audit.py           append-only audit log
  ingestion/
    catalog.py         both catalogs -> metadata with tenant, clearance, ACL and validity window
    parser.py          Docling or PyMuPDF -> clean lines and Markdown tables with page numbers
    chunker.py         structure-aware chunking, tables kept whole or split by rows
    ingest.py          CLI: SHA-256 incremental ingest, file revisions, dense + BM25 vectors, upsert
  retrieval/
    retriever.py       exact-ID, dense, BM25, rank fusion, rerank, in-force prior, relevance gate
    ids.py             reference-number extraction and lookup
    rerank.py          cross-encoder and lexical rerankers
  generation/
    prompt.py          system prompt and numbered context
    llm_gen.py         answers through the model router (phase 5)
    groq_llm.py        Groq-only generator (phase 1, kept for its tests)
    extractive.py      no-LLM fallback
    factory.py         picks the generator
  api/
    main.py            FastAPI routes, login; serves the dashboard at / and the phase 6 chat page at /classic
    deps.py            the logged-in user, role sets (phase 7)
    dashboard_api.py   dashboard read APIs: tabs, overview, quality, retrieval, models, reliability, traces, admin (phase 7)
    static/            dashboard.html, dashboard.js, dashboard.css (phase 7); index.html (chat page, phase 6)
  dashboard/
    traceindex.py      incremental per-request summaries of the trace file (phase 7)
    stats.py           per-bank numbers for each tab, trace list and stage tree (phase 7)
    admin.py           users, roles, ACL, documents and versions, source preview access (phase 7)
tenant_docs/  13 synthetic internal PDFs of the 6 fictional banks + catalog.json
data/     kg.json, bank.sqlite, eval_agent.json, index_meta.json, doc_registry.json, auth_users.json, audit_log.jsonl, hash_idf.json, bm25_df.json,
          id_index.json, eval_*.json, traces.jsonl, qdrant/
scripts/  eval_retrieval.py, hnsw_check.py, show_trace.py, make_tenant_docs.py, seed_users.py,
          eval_agent.py, setup_db.py (Postgres + app role, or --sqlite), build_graph.py (kg.json, Neo4j),
          eval_answers.py (phase 6 answer eval + regression gate), score_live.py (judge live samples)
config/   model_prices.json (example prices: check them)
monitoring/ prometheus/ (prometheus.yml for an app on your machine, prometheus.docker.yml for the compose stack,
          alerts.yml), grafana/ (provisioning, dashboards, build_dashboards.py)
Dockerfile, .dockerignore, docker/entrypoint.sh, docker-compose.yml       (phase 7)
.github/workflows/ci.yml, ruff.toml, ci/eval-baseline/*.json, scripts/ci_env.sh   (phase 7)
infra/aws/  README.md (deployment guide), ec2/ (compose, Caddyfile, user data), terraform/ (ECS Fargate), Dockerfile.dataset
tests/    test_pipeline.py (phase 1), test_phase2.py ... test_phase7.py,
          data/routing_holdout.jsonl (30 routing questions not in the test set),
          data/answer_holdout.jsonl (30 answer-eval questions written for phase 6)
```

## Where the later phases plug in

- **Phase 5 (safety):** done, see above. Conversation memory is still in process (LangGraph `MemorySaver`); with Redis running, a Redis checkpointer can replace it in `supervisor.build()` so several API processes share conversations.
- **Phase 6 (monitoring):** done, see above.
- **Phase 7:** done, see "What phase 7 adds". Still open for a bigger deployment: conversation memory is in process (a Redis checkpointer would let several app containers share it), the cost ledger is SQLite on a volume (`app/observability/opsdb.py` is the one module to swap for Postgres), `prometheus_client` multiprocess mode would be needed for several uvicorn workers in one container, and alerts have no Alertmanager yet.
