"""The dashboard's Evaluation tab (2026-12-30): offline test-set runs and live metrics side by side.

Checked: the trace index reads the output guard, the embedding cache and who wrote each answer; the live
numbers are exact on known traces and only the caller's bank's; the per-question list is the caller's own
for roles that may not read the whole bank's traces; offline runs (answers, retrieval, routing, older
data/eval_*.json files) are read with real-model and fallback answers kept apart; the scripts save
retrieval and routing runs where the tab reads them; role gating and the page itself.
"""
from __future__ import annotations
import dataclasses, json, os, subprocess, sys, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.dashboard import evaluation, traceindex
from app.dashboard.traceindex import answered_by
from app.quality import runs as eval_runs
from app.security import auth

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def tracefile(tmp_path, monkeypatch):
    p = tmp_path / "traces.jsonl"
    monkeypatch.setenv("RAG_TRACE_FILE", str(p))
    traceindex.index().reset()
    yield p
    traceindex.index().reset()


@pytest.fixture()
def runs_dir(tmp_path, monkeypatch):
    d = tmp_path / "eval_runs"
    d.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    s = dataclasses.replace(settings, eval_runs_dir=d, data_dir=data)
    monkeypatch.setattr(evaluation, "settings", s)
    monkeypatch.setattr(eval_runs, "settings", s)
    return d


@pytest.fixture(scope="module")
def client():
    from app.api.main import app
    return TestClient(app)


def login(client, tenant, role):
    u = next(a["username"] for a in auth.demo_logins() if a["tenant_id"] == tenant and a["role"] == role)
    r = client.post("/api/auth/login", json={"username": u, "password": settings.demo_password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _w(p, *recs):
    with open(p, "a", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")


def _trace(tid, tenant="1", user="1", start=None, kind="agent"):
    return {"trace_id": tid, "type": "trace", "tenant_id": tenant, "user_id": user, "role": "COMPLIANCE_OFFICER",
            "kind": kind, "start": start or time.time()}


def _span(tid, stage, status="ok", parent="root", ms=10.0, **meta):
    return {"trace_id": tid, "type": "span", "span_id": f"{stage}-{tid}", "parent_id": parent, "stage": stage,
            "status": status, "latency_ms": ms, "start": time.time(), "input": "q?", "error": None, "meta": meta}


def _question(tid, tenant="1", user="1", writer="groq", grounded=1.0, unsupported=0, knows=True, cache_hit=False,
              emb=(0, 0), ms=100.0, routes=("documents",)):
    recs = [_trace(tid, tenant, user)]
    if cache_hit:
        recs.append(_span(tid, "cache.answer", hit=True, backend="redis"))
    else:
        recs.append(_span(tid, "cache.answer", hit=False, backend="redis"))
        for i in range(emb[1]):
            recs.append({**_span(tid, "cache.embedding", hit=i < emb[0], backend="redis"), "span_id": f"e{i}-{tid}"})
        recs.append(_span(tid, "agent.route", source="rules", routes=list(routes)))
        recs.append(_span(tid, "agent.documents.retrieve", top_rerank=0.8))
        if writer == "extractive":
            recs.append(_span(tid, "llm.groq", status="error", purpose="answer", model="m"))
            recs.append(_span(tid, "llm.fallback", status="fallback", **{"from": "groq", "to": "extractive"}))
            recs.append(_span(tid, "agent.documents.generate", generator="extractive", knows=knows))
        else:
            recs.append(_span(tid, f"llm.{writer}", purpose="answer", model="m", tokens_in=100, tokens_out=20))
            recs.append(_span(tid, "agent.documents.generate", generator=writer, knows=knows))
        recs.append(_span(tid, "agent.synthesize", method="documents"))
        recs.append(_span(tid, "guardrails.output", action="pass" if grounded == 1 else "flag", grounded_share=grounded,
                          unsupported=["x"] * unsupported))
    recs.append(_span(tid, "agent", parent=None, ms=ms, knows=knows, routes=list(routes), cache_hit=cache_hit, attempts=1))
    return recs


# ================================================================ trace index

def test_trace_index_reads_guard_cache_and_writer(tracefile):
    _w(tracefile, *_question("q1", writer="groq", grounded=0.5, unsupported=1, emb=(1, 2)),
       *_question("q2", writer="extractive"), *_question("q3", cache_hit=True))
    ix = traceindex.index()
    a, b, c = ix.get("q1"), ix.get("q2"), ix.get("q3")
    assert (a["grounded_share"], a["unsupported"], a["guard_action"]) == (0.5, 1, "flag")
    assert (a["embed_hits"], a["embed_lookups"], a["cache_backend"], a["router_source"], a["top_rerank"]) == (1, 2, "redis", "rules", 0.8)
    assert answered_by(a) == "groq" and answered_by(b) == "extractive" and answered_by(c) == "cache"


def test_old_phase1_traces_name_their_generator(tracefile):
    _w(tracefile, _trace("old1", kind="ask"), _span("old1", "llm.extractive", model="sentence-overlap"),
       _span("old1", "request", parent=None, knows=True))
    assert answered_by(traceindex.index().get("old1")) == "extractive"


def test_agent_synthesis_by_llm_names_the_model(tracefile):
    _w(tracefile, _trace("s1"), _span("s1", "agent.documents.generate", generator="extractive"),
       _span("s1", "llm.gemini", purpose="synthesis", model="g"), _span("s1", "agent.synthesize", method="llm"),
       _span("s1", "agent", parent=None, knows=True))
    assert answered_by(traceindex.index().get("s1")) == "gemini"


# ================================================================ live numbers

def test_live_numbers_are_exact_and_per_bank(tracefile):
    _w(tracefile, *_question("a1", writer="groq", grounded=0.5, unsupported=1, emb=(1, 2), ms=100),
       *_question("a2", writer="groq", grounded=1.0, emb=(0, 1), ms=300),
       *_question("a3", writer="extractive", grounded=1.0, ms=200),
       *_question("a4", cache_hit=True, ms=5),
       *_question("a5", writer="groq", knows=False, grounded=None, routes=("graph", "documents"), ms=400),
       *_question("b1", tenant="2", writer="gemini", grounded=0.0, unsupported=3, ms=9999))
    d = evaluation.live("1", 24)
    assert d["questions"]["asked"] == 5 and d["answered_by"] == {"groq": 3, "extractive": 1, "cache": 1}
    assert d["writers"] == {"model": 3, "fallback": 1, "cache": 1}
    g = d["generation"]
    assert g["checked_by_guard"] == 3 and g["hallucination_rate"] == round(0.5 / 3, 4)
    assert g["answers_with_unsupported_sentence"] == round(1 / 3, 4)
    assert g["by_writer"]["model"]["hallucination_rate"] == 0.25 and g["by_writer"]["fallback"]["hallucination_rate"] == 0
    assert g["no_answer_rate"] == 0.25          # a5 of the 4 fresh answers
    c = d["cache"]
    assert (c["answer_hits"], c["answer_lookups"], c["answer_hit_rate"]) == (1, 5, 0.2)
    assert (c["embed_hits"], c["embed_lookups"], c["embed_hit_rate"]) == (1, 3, round(1 / 3, 4))
    assert c["backend_seen"] == {"redis": 5} and "server_since_start" in c
    assert d["routing"]["combos"] == {"documents": 4, "graph+documents": 1} and d["routing"]["multi_tool_rate"] == 0.2
    assert d["latency"]["p50_ms"] == 200 and d["latency"]["p95_ms"] == 400 and d["latency"]["p50_cache_hit_ms"] == 5
    assert sum(r["questions"] for r in d["series"]) == 5 and d["bucket"] == "hour"
    assert "b1" not in json.dumps(d) and 9999 not in [r["latency_ms"] for r in d["recent"]]
    assert evaluation.live("2", 24)["generation"]["hallucination_rate"] == 1.0


def test_live_window_and_own_list(tracefile):
    old = time.time() - 3 * 3600
    _w(tracefile, *_question("w1", user="1"), *_question("w2", user="7"))
    _w(tracefile, *[{**r, "start": old} if r.get("type") == "trace" else r for r in _question("w3", user="1")])
    assert evaluation.live("1", 1)["questions"]["asked"] == 2
    assert evaluation.live("1", 6)["questions"]["asked"] == 3
    own = evaluation.live("1", 6, user_id="1")
    assert own["recent_scope"] == "own" and {r["trace_id"] for r in own["recent"]} == {"w1", "w3"}
    assert own["questions"]["asked"] == 3      # totals stay the bank's


def test_live_with_no_questions_shows_no_numbers(tracefile):
    d = evaluation.live("1", 24)
    assert d["questions"]["asked"] == 0 and d["generation"]["hallucination_rate"] is None
    assert d["latency"]["p50_ms"] is None and d["cache"]["answer_hit_rate"] is None and d["recent"] == []


# ================================================================ offline runs

def _answer_run(set_name="holdout120", live=True, ts=None):
    rows = [
        {"id": "B1", "category": "versioning_current", "routes": ["documents"], "live_llm": True, "answered_by": "groq",
         "latency_ms": 900, "cost_usd": 0.001, "llm_calls": 1, "scores": {"faithfulness": 0.5, "expects_refusal": False}},
        {"id": "B2", "category": "supersession", "routes": ["documents"], "live_llm": True, "answered_by": "groq",
         "latency_ms": 1100, "cost_usd": 0.001, "llm_calls": 1, "scores": {"faithfulness": 1.0, "expects_refusal": False}},
        {"id": "B3", "category": "versioning_current", "routes": ["documents"], "live_llm": False, "answered_by": "extractive",
         "latency_ms": 200, "cost_usd": 0, "llm_calls": 0, "scores": {"faithfulness": 1.0, "expects_refusal": False}}]
    return {"set": set_name, "judge": "offline", "mode": "live" if live else "standard", "endpoint": "agent",
            "ts": ts or time.time(), "answered_by": {"groq": 2, "extractive": 1}, "model_answers": 2, "fallback_answers": 1,
            "fallback_share": 0.3333, "valid_for_model_metrics": False,
            "summary": {"n": 3, "faithfulness": 0.8333, "answer_correctness": 0.7},
            "summary_model": {"n": 2, "faithfulness": 0.75, "faithfulness_n": 2, "answer_correctness": 0.6},
            "summary_fallback": {"n": 1, "faithfulness": 1.0, "answer_correctness": 0.9}, "rows": rows}


def test_offline_answer_runs_keep_model_and_fallback_apart(runs_dir):
    (runs_dir / "answers-holdout120-offline-20261230T000000Z.json").write_text(json.dumps(_answer_run()), encoding="utf-8")
    d = evaluation.offline()
    a = d["answers"]["latest"][0]
    assert a["headline"] == "model answers only" and a["real_model"] and a["model_answers"] == 2
    assert a["metrics"]["faithfulness"] == 0.75 and a["hallucination_rate"] == 0.25
    assert a["answers_with_unsupported_claim"] == 0.5                  # B1 of the two model answers
    assert a["metrics_fallback"]["answer_correctness"] == 0.9 and a["valid_for_model_metrics"] is False
    assert a["routing"]["ok"] == 2 and a["routing"]["n"] == 3           # B2 (supersession) needs the graph
    assert a["latency_ms_p50"] == 900 and a["latency_ms_p95"] == 1100 and a["cost_usd"] == 0.002
    assert d["sets"] == ["holdout120"] and len(d["answers"]["history"]) == 1


def test_offline_extractive_run_is_marked(runs_dir):
    run = {"set": "holdout30", "judge": "offline", "ts": time.time(), "generators": {"extractive": 26, "none": 4},
           "summary": {"n": 30, "faithfulness": 1.0}, "rows": []}
    (runs_dir / "answers-holdout30-offline-20261227T000000Z.json").write_text(json.dumps(run), encoding="utf-8")
    a = evaluation.offline()["answers"]["latest"][0]
    assert a["real_model"] is False and a["headline"].startswith("extractive fallback")


def test_retrieval_and_routing_runs_and_older_files(runs_dir):
    m = {"recall@1": 0.9, "mrr@10": 0.95, "in_force_first": 1.0, "by_category": {"exact_id": "18/18"}}
    eval_runs.save_kind("retrieval", {"set": "holdout120", "mode": "hybrid", "metrics": m})
    eval_runs.save_kind("routing", {"set": "holdout120", "routing": {"ok": 108, "n": 120, "accuracy": 0.9, "by_category": {}}})
    data = evaluation.settings.data_dir
    (data / "eval_hybrid.json").write_text(json.dumps({"records": [], "metrics": {"recall@1": 0.95}}), encoding="utf-8")
    (data / "eval_hybrid-holdout120.json").write_text(json.dumps({"records": [], "metrics": {"recall@1": 0.85}}), encoding="utf-8")
    (data / "eval_agent.json").write_text(json.dumps({"routing": {"total": 128, "n": 128, "by_category": {},
                                                                  "holdout": {"ok": 30, "n": 30}}}), encoding="utf-8")
    d = evaluation.offline()
    ret = {(r["set"], r["source"]): r for r in d["retrieval"]["latest"]}
    assert ret[("holdout120", "run")]["metrics"]["recall@1"] == 0.9       # the older file written with it is skipped
    assert ret[("test128", "older file")]["metrics"]["recall@1"] == 0.95
    rou = {r["set"]: r for r in d["routing"]["latest"]}
    assert rou["holdout120"]["routing"]["accuracy"] == 0.9 and rou["test128"]["routing"]["accuracy"] == 1.0
    assert rou["test128"]["routing"]["holdout"] == {"ok": 30, "n": 30} and rou["test128"]["source"] == "older file"
    assert set(d["sets"]) == {"holdout120", "test128"}
    # the Quality tab and /metrics read only top-level answer runs: the subfolders don't confuse them
    assert not list(runs_dir.glob("latest-*.json"))


def test_eval_agent_routing_only_saves_a_run(tmp_path):
    env = {**os.environ, "EVAL_RUNS_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "scripts/eval_agent.py", "--routing-only"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    files = list((tmp_path / "routing").glob("routing-test128-*.json"))
    assert len(files) == 1
    run = json.loads(files[0].read_text(encoding="utf-8"))
    assert run["kind"] == "routing" and run["routing"]["n"] == 128 and run["routing"]["holdout"]["n"] == 30


# ================================================================ API and page

def test_evaluation_api_is_gated_and_per_bank(client, tracefile):
    _w(tracefile, *_question("t1", tenant="1"), *_question("t2", tenant="2"))
    h = login(client, "1", "COMPLIANCE_OFFICER")
    assert "evaluation" in client.get("/api/dashboard/tabs", headers=h).json()["tabs"]
    live = client.get("/api/dashboard/evaluation/live?hours=24", headers=h)
    assert live.status_code == 200 and live.json()["tenant_id"] == "1"
    assert [r["trace_id"] for r in live.json()["recent"]] == ["t1"]
    assert client.get("/api/dashboard/evaluation/offline", headers=h).status_code == 200
    assert client.get("/api/dashboard/evaluation/live?hours=0", headers=h).status_code == 422
    bo = login(client, "1", "BRANCH_OPS")
    assert "evaluation" not in client.get("/api/dashboard/tabs", headers=bo).json()["tabs"]
    for p in ["/api/dashboard/evaluation/live", "/api/dashboard/evaluation/offline"]:
        assert client.get(p, headers=bo).status_code == 403
        assert client.get(p).status_code == 401


def test_super_admin_sees_bank_totals_but_only_own_questions(client, tracefile):
    _w(tracefile, *_question("u1", tenant="1", user="someone-else"))
    d = client.get("/api/dashboard/evaluation/live", headers=login(client, "1", "SUPER_ADMIN")).json()
    assert d["recent_scope"] == "own" and d["recent"] == [] and d["questions"]["asked"] == 1


def test_page_has_the_tab(client):
    js = client.get("/static/dashboard.js").text
    assert "loadEvaluation" in js and "/api/dashboard/evaluation/live" in js and "setInterval" in js
    assert 'id="tab-evaluation"' in client.get("/").text
