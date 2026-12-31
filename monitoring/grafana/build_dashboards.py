"""Writes the Grafana dashboards (dashboards/*.json) from the panel lists below.

    python3 monitoring/grafana/build_dashboards.py

Edit the lists and run it again; Grafana picks the files up (provisioning/dashboards/rag.yml).
Every query uses the metrics in app/observability/metrics.py; $tenant is the bank's code.
"""
from __future__ import annotations
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "dashboards"
DS = {"type": "prometheus", "uid": "prometheus"}
T = 'tenant=~"$tenant"'


def ts(title, exprs, unit="short", w=12, h=8, stack=False, desc=""):
    return {"type": "timeseries", "title": title, "description": desc, "datasource": DS, "gridPos": {"w": w, "h": h},
            "fieldConfig": {"defaults": {"unit": unit, "custom": {"stacking": {"mode": "normal" if stack else "none"},
                                                                  "fillOpacity": 15 if stack else 5}}, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
            "targets": [{"datasource": DS, "expr": e, "legendFormat": l, "refId": chr(65 + i)} for i, (e, l) in enumerate(exprs)]}


def stat(title, expr, unit="short", w=4, h=4, thresholds=None, desc="", decimals=None, legend=""):
    d = {"unit": unit, "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "green", "value": None}]}}
    if decimals is not None:
        d["decimals"] = decimals
    return {"type": "stat", "title": title, "description": desc, "datasource": DS, "gridPos": {"w": w, "h": h},
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "none",
                        "textMode": "auto"},
            "targets": [{"datasource": DS, "expr": expr, "legendFormat": legend, "refId": "A", "instant": True}]}


def bars(title, expr, legend, unit="percentunit", w=12, h=8, desc="", mx=1):
    return {"type": "bargauge", "title": title, "description": desc, "datasource": DS, "gridPos": {"w": w, "h": h},
            "fieldConfig": {"defaults": {"unit": unit, "min": 0, "max": mx,
                                         "thresholds": {"mode": "absolute", "steps": [
                                             {"color": "red", "value": None}, {"color": "orange", "value": 0.6},
                                             {"color": "green", "value": 0.8}]}}, "overrides": []},
            "options": {"orientation": "horizontal", "displayMode": "gradient", "reduceOptions": {"calcs": ["lastNotNull"]}},
            "targets": [{"datasource": DS, "expr": expr, "legendFormat": legend, "refId": "A", "instant": True}]}


def table(title, expr, w=12, h=8, desc=""):
    return {"type": "table", "title": title, "description": desc, "datasource": DS, "gridPos": {"w": w, "h": h},
            "fieldConfig": {"defaults": {}, "overrides": []}, "options": {"showHeader": True},
            "transformations": [{"id": "labelsToFields", "options": {}}],
            "targets": [{"datasource": DS, "expr": expr, "format": "table", "instant": True, "refId": "A"}]}


def row(title):
    return {"type": "row", "title": title, "collapsed": False, "gridPos": {"w": 24, "h": 1}, "panels": []}


def p95(metric, by, sel=""):
    return f'histogram_quantile(0.95, sum by (le, {by}) (rate({metric}_bucket{{{sel}}}[5m])))'


TENANT_VAR = {"name": "tenant", "label": "Bank", "type": "query", "datasource": DS,
              "query": {"query": "label_values(rag_queries_total, tenant)", "refId": "tenant"},
              "definition": "label_values(rag_queries_total, tenant)", "includeAll": True, "multi": True,
              "allValue": ".*", "current": {"text": "All", "value": "$__all"}, "refresh": 2}


def dashboard(uid, title, panels, desc, tenant=True):
    x = y = 0
    rowh = 0
    laid = []
    for i, p in enumerate(panels, 1):
        g = p["gridPos"]
        if p["type"] == "row":
            x, y = 0, y + rowh
            rowh = 0
        if x + g["w"] > 24:
            x, y, rowh = 0, y + rowh, 0
        p["gridPos"] = {**g, "x": x, "y": y}
        p["id"] = i
        x += g["w"]
        rowh = max(rowh, g["h"])
        if p["type"] == "row":
            x, y, rowh = 0, y + 1, 0
        laid.append(p)
    return {"uid": uid, "title": title, "description": desc, "tags": ["rbi-rag", "phase6"], "timezone": "browser",
            "schemaVersion": 39, "version": 1, "editable": True, "refresh": "30s",
            "time": {"from": "now-6h", "to": "now"},
            "templating": {"list": [TENANT_VAR] if tenant else []},
            "links": [{"title": "RBI RAG dashboards", "type": "dashboards", "tags": ["rbi-rag"], "asDropdown": True}],
            "annotations": {"list": []}, "panels": laid}


overview = dashboard("rag-overview", "RBI RAG - Overview", [
    stat("Requests / min", 'sum(rate(rag_http_requests_total{route=~"/api/.*"}[5m])) * 60', "short", decimals=1),
    stat("p95 answer latency", p95("rag_http_request_duration_seconds", "route", 'route=~"/api/(ask|chat)"').replace("sum by (le, route)", "sum by (le)"), "s",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 4}, {"color": "red", "value": 8}]),
    stat("5xx share (5 min)", 'sum(rate(rag_http_requests_total{route=~"/api/.*",status=~"5.."}[5m])) / clamp_min(sum(rate(rag_http_requests_total{route=~"/api/.*"}[5m])), 1e-9)',
         "percentunit", thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 0.01}, {"color": "red", "value": 0.05}]),
    stat("Answer cache hit rate", f'sum(rate(rag_answer_cache_lookups_total{{result="hit",{T}}}[1h])) / clamp_min(sum(rate(rag_answer_cache_lookups_total{{{T}}}[1h])), 1e-9)', "percentunit"),
    stat("LLM cost today (USD)", f'sum(rag_cost_today_usd{{{T}}})', "currencyUSD", decimals=4),
    stat("Breakers open", 'count(rag_breaker_state == 2) or vector(0)', "short",
         thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
    ts("Requests by route", [('sum by (route) (rate(rag_http_requests_total{route=~"/api/.*"}[5m]))', "{{route}}")], "reqps"),
    ts("p50 / p95 latency by route", [(p95("rag_http_request_duration_seconds", "route", 'route=~"/api/(ask|chat|auth/login)"'), "p95 {{route}}"),
                                      ('histogram_quantile(0.5, sum by (le, route) (rate(rag_http_request_duration_seconds_bucket{route=~"/api/(ask|chat)"}[5m])))', "p50 {{route}}")], "s"),
    ts("Questions by outcome", [(f'sum by (outcome) (rate(rag_queries_total{{{T}}}[5m]))', "{{outcome}}")], "reqps", stack=True),
    ts("Questions by bank", [(f'sum by (tenant) (rate(rag_queries_total{{{T}}}[5m]))', "{{tenant}}")], "reqps", stack=True),
    ts("HTTP status codes", [('sum by (status) (rate(rag_http_requests_total{route=~"/api/.*"}[5m]))', "{{status}}")], "reqps", stack=True),
    ts("Rate-limited (429) by scope", [(f'sum by (scope) (rate(rag_rate_limited_total{{{T}}}[5m]))', "{{scope}}")], "reqps"),
], "Traffic, latency, errors, cache and cost at a glance")

quality = dashboard("rag-quality", "RBI RAG - Quality", [
    row("Offline evaluation (scripts/eval_answers.py, latest saved run)"),
    bars("Test set (128, tuned on)", 'rag_eval_score{set="test128",metric=~"faithfulness|answer_relevance|context_precision|context_recall|answer_correctness|refusal_accuracy"}',
         "{{metric}} ({{judge}})", desc="Retrieval and routing were tuned on these questions, so the scores are optimistic."),
    bars("Held-out set (30, not tuned on)", 'rag_eval_score{set="holdout30",metric=~"faithfulness|answer_relevance|context_precision|context_recall|answer_correctness|refusal_accuracy"}',
         "{{metric}} ({{judge}})"),
    stat("Days since last eval run", '(time() - max(rag_eval_run_timestamp_seconds)) / 86400', "short", decimals=1,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 3}, {"color": "red", "value": 7}]),
    stat("False refusal rate (held-out)", 'max(rag_eval_score{set="holdout30",metric="false_refusal_rate"})', "percentunit"),
    stat("Refusal accuracy (held-out)", 'max(rag_eval_score{set="holdout30",metric="refusal_accuracy"})', "percentunit"),
    row("Online quality (live answers)"),
    stat("Thumbs-up rate (24 h)", f'sum(increase(rag_feedback_total{{rating="up",{T}}}[24h])) / clamp_min(sum(increase(rag_feedback_total{{{T}}}[24h])), 1e-9)', "percentunit", w=6),
    stat("Ratings (24 h)", f'sum(increase(rag_feedback_total{{{T}}}[24h]))', "short", w=6, decimals=0),
    stat("Sampled answers: mean faithfulness (6 h)", f'sum(rate(rag_online_faithfulness_sum{{{T}}}[6h])) / clamp_min(sum(rate(rag_online_faithfulness_count{{{T}}}[6h])), 1e-9)', "percentunit", w=6,
         thresholds=[{"color": "red", "value": None}, {"color": "orange", "value": 0.7}, {"color": "green", "value": 0.85}]),
    stat("Samples (24 h)", f'sum(increase(rag_online_samples_total{{{T}}}[24h]))', "short", w=6, decimals=0),
    ts("Thumbs up / down", [(f'sum by (rating) (increase(rag_feedback_total{{{T}}}[1h]))', "{{rating}}")], "short", stack=True),
    ts("Faithfulness of sampled answers", [(f'sum by (endpoint) (rate(rag_online_faithfulness_sum{{{T}}}[1h])) / sum by (endpoint) (rate(rag_online_faithfulness_count{{{T}}}[1h]))', "{{endpoint}}")], "percentunit"),
    ts("\"I don't know\" share", [(f'sum(rate(rag_queries_total{{outcome="dont_know",{T}}}[15m])) / clamp_min(sum(rate(rag_queries_total{{outcome!="blocked",{T}}}[15m])), 1e-9)', "don't know")], "percentunit"),
    ts("Guardrails", [(f'sum by (stage, reason) (rate(rag_guardrail_blocks_total{{{T}}}[15m]))', "blocked {{stage}}/{{reason}}"),
                      (f'sum by (action) (rate(rag_guardrail_rewrites_total{{{T}}}[15m]))', "output {{action}}")], "reqps"),
], "Offline eval scores, thumbs up/down and the faithfulness of sampled live answers")

retrieval = dashboard("rag-retrieval", "RBI RAG - Retrieval", [
    ts("Retrieval stage latency (p95)", [(p95("rag_stage_duration_seconds", "stage", 'stage=~"retrieval.*|agent.documents.*|cache.embedding"'), "{{stage}}")], "s", w=24),
    ts("Best chunk score (p50 / p10)", [('histogram_quantile(0.5, sum by (le, endpoint) (rate(rag_retrieval_top_score_bucket[15m])))', "p50 {{endpoint}}"),
                                       ('histogram_quantile(0.1, sum by (le, endpoint) (rate(rag_retrieval_top_score_bucket[15m])))', "p10 {{endpoint}}")], "short"),
    ts("Retrieval refusals by reason", [('sum by (reason) (rate(rag_retrieval_refusals_total[15m]))', "{{reason}}")], "reqps", stack=True),
    ts("Agent routes", [('sum by (tool) (rate(rag_agent_routes_total[15m]))', "{{tool}}")], "reqps", stack=True),
    ts("Corrective retrieval", [('sum(rate(rag_crag_retries_total[15m]))', "retries"), ('sum by (verdict) (rate(rag_crag_verdicts_total[15m]))', "chosen: {{verdict}}")], "reqps"),
    ts("Citations per answer (p50)", [('histogram_quantile(0.5, sum by (le, endpoint) (rate(rag_answer_citations_bucket[15m])))', "{{endpoint}}")], "short"),
    ts("Embedding and answer cache", [('sum by (event) (rate(rag_cache_events_total{kind="embedding"}[15m]))', "embedding {{event}}"),
                                      ('sum by (event) (rate(rag_cache_events_total{kind="answer"}[15m]))', "answer {{event}}")], "reqps"),
    ts("Context chunks dropped (indirect injection)", [(f'sum by (tenant) (rate(rag_context_chunks_dropped_total{{{T}}}[15m]))', "{{tenant}}")], "reqps"),
    ts("SQL and graph stages (p95)", [(p95("rag_stage_duration_seconds", "stage", 'stage=~"sql.*|graph.*|agent.sql|agent.graph"'), "{{stage}}")], "s"),
], "Where retrieval spends time, how confident it is, and what the agent does")

models = dashboard("rag-models-cost", "RBI RAG - Models and cost", [
    stat("Cost today (USD)", f'sum(rag_cost_today_usd{{{T}}})', "currencyUSD", decimals=4, w=6),
    stat("Cost per question p50 (1 h)", 'histogram_quantile(0.5, sum by (le) (rate(rag_query_cost_usd_bucket[1h])))', "currencyUSD", decimals=5, w=6),
    stat("Questions today", f'sum(rag_queries_today{{{T}}})', "short", decimals=0, w=6),
    stat("Unpriced LLM calls (24 h)", 'sum(increase(rag_llm_unpriced_calls_total[24h])) or vector(0)', "short", w=6, decimals=0,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
    ts("Cost per hour by bank (USD)", [(f'sum by (tenant) (increase(rag_llm_cost_usd_total{{{T}}}[1h]))', "{{tenant}}")], "currencyUSD", stack=True),
    ts("Cost per hour by model (USD)", [(f'sum by (provider, model) (increase(rag_llm_cost_usd_total{{{T}}}[1h]))', "{{provider}}/{{model}}")], "currencyUSD", stack=True),
    ts("Tokens per minute", [(f'sum by (provider, direction) (rate(rag_llm_tokens_total{{{T}}}[5m])) * 60', "{{provider}} {{direction}}")], "short"),
    ts("LLM calls by provider and status", [('sum by (provider, status) (rate(rag_llm_calls_total[5m]))', "{{provider}} {{status}}")], "reqps"),
    ts("LLM latency p95", [(p95("rag_llm_call_duration_seconds", "provider, model"), "{{provider}}/{{model}}")], "s"),
    ts("Who wrote the answer", [('sum by (generator) (rate(rag_answers_by_generator_total[15m]))', "{{generator}}")], "reqps", stack=True),
    ts("Model fallbacks", [('sum by (from_provider, to_provider) (rate(rag_llm_fallbacks_total[15m]))', "{{from_provider}} -> {{to_provider}}")], "reqps"),
    ts("LLM calls by purpose", [('sum by (purpose) (rate(rag_llm_calls_total{status="ok"}[15m]))', "{{purpose}}")], "reqps", stack=True),
], "Tokens, cost per bank and model (USD from config/model_prices.json), fallbacks")

reliability = dashboard("rag-reliability", "RBI RAG - Reliability", [
    table("Circuit breakers (0 closed, 1 half open, 2 open)", 'rag_breaker_state', w=8),
    ts("Breaker state", [('max by (dependency) (rag_breaker_state)', "{{dependency}}")], "short", w=16),
    ts("Breaker changes and refused calls", [('sum by (dependency, to) (increase(rag_breaker_transitions_total[15m]))', "{{dependency}} -> {{to}}"),
                                             ('sum by (dependency) (increase(rag_breaker_rejections_total[15m]))', "refused {{dependency}}")], "short"),
    ts("Dependency failures (each try)", [('sum by (dependency) (rate(rag_dependency_failures_total[5m]))', "{{dependency}}")], "reqps"),
    ts("Stage errors", [('topk(10, sum by (stage) (rate(rag_stage_errors_total[5m])))', "{{stage}}")], "reqps"),
    ts("Degraded answers", [(f'sum by (endpoint, tenant) (rate(rag_answers_degraded_total{{{T}}}[15m]))', "{{endpoint}} {{tenant}}")], "reqps"),
    ts("Gateway refusals", [('sum by (decision) (rate(rag_gateway_refusals_total[5m]))', "{{decision}}")], "reqps", stack=True),
    ts("Cache fell back to memory", [('sum by (op) (rate(rag_cache_fallbacks_total[5m]))', "{{op}}")], "reqps"),
    ts("Process memory and CPU", [('process_resident_memory_bytes{job="rag-app"}', "RSS"),
                                  ('rate(process_cpu_seconds_total{job="rag-app"}[5m])', "CPU cores")], "short"),
    ts("Monitoring errors", [('sum by (where) (rate(rag_observability_errors_total[5m]))', "{{where}}")], "reqps",
       desc="Failures inside metrics, cost or sample recording. Answers are not affected."),
], "Breakers, dependency failures, errors, degraded answers and gateway refusals")

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, d in [("overview", overview), ("quality", quality), ("retrieval", retrieval),
                    ("models-and-cost", models), ("reliability", reliability)]:
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
        print(f"{name}.json: {len(d['panels'])} panels")
