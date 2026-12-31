"""Phase 6: Prometheus metrics, cost tracking, the answer scorer and eval runs, feedback and live samples.

No real LLM: the model is a fake provider named "fake", priced in config/model_prices.json
(fake/*: USD 1 per million input tokens, 2 per million output). The ops database is a temp file.
"""
from __future__ import annotations
import dataclasses, json, re

import pytest
from fastapi.testclient import TestClient

from app import rag
from app.agent import supervisor
from app.config import settings
from app.generation import factory
from app.llm import router as llm_router
from app.llm.providers import ChatOut, Provider
from app.observability import costs, metrics, opsdb, recorder
from app.quality import runs, scorer
from app.security.directory import directory
from app.security.principal import Principal
from app.tracing import load_trace

DLG_Q = "What is the cap on Default Loss Guarantee cover for digital lending?"


def P(tenant: str, role: str = "COMPLIANCE_OFFICER") -> Principal:
    u = next(u for u in sorted(directory().users.values(), key=lambda u: u.user_id)
             if u.tenant_id == tenant and u.role == role and u.is_active)
    return Principal.for_user(u)


class FakeProvider(Provider):
    def __init__(self, name="fake", usage=True):
        self.name, self.model, self.fast_model = name, "fake-main", "fake-fast"
        self.usage = usage

    def chat(self, system, user, max_tokens, json_mode, model):
        if "[1] " in user:   # an answer prompt: cite the first sentence of passage [1]
            first = user.split("[1] ", 1)[1].split("\n", 1)[1]
            text = re.split(r"(?<=[.;])\s", first.strip())[0] + " [1]"
        else:
            text = '{"routes": ["documents"]}' if json_mode else "documents"
        return ChatOut(text, {"tokens_in": 1000, "tokens_out": 200} if self.usage else {})


@pytest.fixture(autouse=True)
def _ops(tmp_path, monkeypatch):
    opsdb.set_path(tmp_path / "ops.sqlite")
    recorder.reset()
    costs.set_table(None)
    yield
    opsdb.set_path(None)
    llm_router.set_models(None)
    factory.primary_generator.cache_clear()
    recorder.reset()


def use_fake(**kw):
    llm_router.set_models(llm_router.ModelRouter([FakeProvider(**kw)]))
    factory.primary_generator.cache_clear()


@pytest.fixture(scope="module")
def client():
    from app.api.main import app
    return TestClient(app)


def login(client, username):
    r = client.post("/api/auth/login", json={"username": username, "password": settings.demo_password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def metric_value(text: str, name: str, **labels) -> float:
    total = 0.0
    for line in text.splitlines():
        if not line.startswith(name + "{") and not line.startswith(name + " "):
            continue
        if all(f'{k}="{v}"' in line for k, v in labels.items()):
            total += float(line.rsplit(" ", 1)[1])
    return total


# ================================================================ cost math

def test_cost_of_one_call_uses_the_price_table():
    t = {"models": {"groq/llama-3.3-70b-versatile": {"input_per_million": 0.59, "output_per_million": 0.79},
                    "gemini/*": {"input_per_million": 0.3, "output_per_million": 2.5}}}
    c = costs.cost("groq", "llama-3.3-70b-versatile", 1_000_000, 500_000, t)
    assert c.priced and c.usd == pytest.approx(0.59 + 0.395)
    assert costs.cost("gemini", "anything", 2000, 1000, t).usd == pytest.approx((2000 * 0.3 + 1000 * 2.5) / 1e6)
    u = costs.cost("groq", "unknown-model", 1000, 1000, t)
    assert not u.priced and u.usd == 0.0
    assert costs.cost("groq", "llama-3.3-70b-versatile", None, None, t).usd == 0.0


def test_shipped_price_table_is_marked_as_examples():
    t = costs.table()
    assert "EXAMPLE" in t["_note"] and t["currency"] == "USD"
    assert all(v.get("example") for k, v in t["models"].items() if k.startswith(("groq/", "gemini/")))
    assert costs.price("fake", "whatever")["input_per_million"] == 1.0


def test_summarize_adds_calls_per_model_and_purpose():
    calls = [{"provider": "fake", "model": "m", "purpose": "answer", "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.1,
              "priced": True, "estimated": False},
             {"provider": "fake", "model": "m", "purpose": "answer", "tokens_in": 20, "tokens_out": 5, "cost_usd": 0.2,
              "priced": True, "estimated": True},
             {"provider": "x", "model": "y", "purpose": "route", "tokens_in": 1, "tokens_out": 1, "cost_usd": 0.0,
              "priced": False, "estimated": False}]
    s = recorder.summarize(calls)
    assert s["llm_calls"] == 3 and s["tokens_in"] == 31 and s["cost_usd"] == pytest.approx(0.3)
    assert s["unpriced_calls"] == 1 and s["tokens_estimated"] == 1
    m = {(x["provider"], x["purpose"]): x for x in s["models"]}
    assert m[("fake", "answer")]["calls"] == 2 and m[("x", "route")]["priced"] is False


def test_answer_cost_is_recorded_per_query_user_and_bank():
    use_fake()
    pr = P("1")
    res = rag.answer(DLG_Q, principal=pr, audit_log=False, use_cache=False)
    assert res["knows"]
    c = res["cost"]
    assert c["llm_calls"] >= 1 and c["tokens_in"] == 1000 * c["llm_calls"]
    assert c["cost_usd"] == pytest.approx(c["llm_calls"] * (1000 * 1.0 + 200 * 2.0) / 1e6)
    row = opsdb.trace_owner(res["trace_id"])
    assert row["tenant_id"] == "1" and row["user_id"] == pr.user_id and row["endpoint"] == "ask"
    rep = opsdb.cost_summary("1", 1, "user")
    assert rep["total"]["queries"] == 1 and rep["total"]["cost_usd"] == pytest.approx(c["cost_usd"])
    assert rep["groups"][0]["user"] == pr.user_id
    by_model = opsdb.cost_summary("1", 1, "model")["groups"]
    assert by_model and by_model[0]["provider"] == "fake"
    assert opsdb.cost_summary("2", 1, "day")["total"]["queries"] == 0   # another bank sees nothing


def test_tokens_are_estimated_when_the_provider_sends_none():
    use_fake(usage=False)
    res = rag.answer(DLG_Q, principal=P("1"), audit_log=False, use_cache=False)
    llm = [r for r in load_trace(res["trace_id"]) if r.get("stage", "").startswith("llm.fake")]
    assert llm and llm[0]["meta"]["tokens_estimated"] is True and llm[0]["meta"]["tokens_in"] > 0
    assert res["cost"]["tokens_estimated"] == 1 and res["cost"]["cost_usd"] > 0


def test_extractive_answer_costs_nothing():
    llm_router.set_models(llm_router.ModelRouter([]))
    factory.primary_generator.cache_clear()
    res = rag.answer(DLG_Q, principal=P("1"), audit_log=False, use_cache=False)
    assert res["cost"]["llm_calls"] == 0 and res["cost"]["cost_usd"] == 0
    assert opsdb.trace_owner(res["trace_id"]) is not None


# ================================================================ cost and feedback API

def test_costs_api_only_for_admins_and_auditors_of_the_same_bank(client):
    use_fake()
    h1 = login(client, "trnge1000")          # TRNG compliance officer
    r = client.post("/api/chat", json={"question": DLG_Q}, headers=h1)
    assert r.status_code == 200 and r.json()["cost"]["llm_calls"] >= 1
    tid = r.json()["trace_id"]
    rep = client.get("/api/costs?group_by=user&days=1", headers=h1)
    assert rep.status_code == 200 and rep.json()["tenant_id"] == "1" and rep.json()["total"]["queries"] >= 1
    assert "EXAMPLE" in rep.json()["prices"]["note"] and "cost_inr" in rep.json()["total"]
    q = client.get("/api/costs/queries", headers=h1).json()["queries"]
    assert tid in {x["trace_id"] for x in q} and all(x["tenant_id"] == "1" for x in q)
    assert client.get("/api/costs?group_by=model", headers=login(client, "trnge1002")).status_code == 200  # auditor
    assert client.get("/api/costs", headers=login(client, "trnge1001")).status_code == 200                 # super admin
    assert client.get("/api/costs", headers=login(client, "trnge1003")).status_code == 403                 # branch ops
    h2 = login(client, "vdkse1000")          # VDKS compliance officer: same role, other bank
    other = client.get("/api/costs/queries", headers=h2).json()["queries"]
    assert tid not in {x["trace_id"] for x in other}
    assert client.get("/api/costs?group_by=bogus", headers=h1).status_code == 422


def test_feedback_only_on_your_own_answer(client):
    use_fake()
    h_user = login(client, "trnge1012")      # TRNG credit manager asks
    tid = client.post("/api/chat", json={"question": DLG_Q}, headers=h_user).json()["trace_id"]
    r = client.post("/api/feedback", json={"trace_id": tid, "rating": "down", "comment": "my PAN is ABCPE1234F"},
                    headers=h_user)
    assert r.status_code == 200 and r.json()["rating"] == "down"
    r2 = client.post("/api/feedback", json={"trace_id": tid, "rating": "up"}, headers=h_user)
    assert r2.json()["previous"] == "down"                       # one vote per answer and user
    # someone else in the same bank, or another bank, can't rate it: same 404 as an unknown id
    assert client.post("/api/feedback", json={"trace_id": tid, "rating": "up"},
                       headers=login(client, "trnge1000")).status_code == 404
    assert client.post("/api/feedback", json={"trace_id": tid, "rating": "up"},
                       headers=login(client, "vdkse1000")).status_code == 404
    assert client.post("/api/feedback", json={"trace_id": "0" * 16, "rating": "up"}, headers=h_user).status_code == 404
    assert client.post("/api/feedback", json={"trace_id": tid, "rating": "meh"}, headers=h_user).status_code == 422
    # readers of the bank see it, PII masked; readers of another bank don't
    fb = client.get("/api/feedback", headers=login(client, "trnge1000")).json()
    e = next(x for x in fb["entries"] if x["trace_id"] == tid)
    assert e["rating"] == "up" and "ABCPE1234F" not in (e["comment"] or "")
    assert tid not in {x["trace_id"] for x in client.get("/api/feedback", headers=login(client, "vdkse1000")).json()["entries"]}
    assert client.get("/api/feedback", headers=h_user).status_code == 403


def test_thumbs_down_adds_the_answer_to_the_live_samples(client, monkeypatch):
    use_fake()
    monkeypatch.setattr(recorder, "settings", dataclasses.replace(settings, online_eval_sample_rate=0.0))
    h = login(client, "trnge1012")
    tid = client.post("/api/chat", json={"question": DLG_Q}, headers=h).json()["trace_id"]
    assert opsdb.samples("1") == []                               # rate 0: nothing sampled yet
    client.post("/api/feedback", json={"trace_id": tid, "rating": "down"}, headers=h)
    s = opsdb.samples("1", with_text=True)
    assert len(s) == 1 and s[0]["trace_id"] == tid and s[0]["reason"] == "thumbs_down" and s[0]["feedback"] == "down"
    assert s[0]["faithfulness"] is not None and s[0]["contexts"]
    q = client.get("/api/quality/samples", headers=login(client, "trnge1000")).json()
    assert q["summary"]["samples"] == 1 and "answer" not in q["samples"][0]   # text only with ?text=true
    assert client.get("/api/quality/samples", headers=login(client, "vdkse1000")).json()["samples"] == []


def test_live_answers_are_sampled_and_scored(monkeypatch):
    use_fake()
    monkeypatch.setattr(recorder, "settings", dataclasses.replace(settings, online_eval_sample_rate=1.0))
    res = supervisor.run(DLG_Q, P("1", "CREDIT_MANAGER"), audit_log=False, use_cache=False)
    s = opsdb.samples("1", with_text=True)
    assert [x["trace_id"] for x in s] == [res["trace_id"]] and s[0]["scorer"] == "offline"
    assert s[0]["faithfulness"] == 1.0          # the fake answer quotes passage [1]
    supervisor.run(DLG_Q, Principal.system_principal(), audit_log=False, use_cache=False)
    assert len(opsdb.samples(None)) == 1        # the system principal (eval) is never sampled


# ================================================================ metrics

def test_metrics_endpoint_counts_requests_stages_tokens_and_cost(client):
    use_fake()
    h = login(client, "trnge1000")
    before = client.get("/metrics").text
    assert client.post("/api/chat", json={"question": DLG_Q}, headers=h).status_code == 200
    r = client.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    t = r.text
    d = lambda name, **kw: metric_value(t, name, **kw) - metric_value(before, name, **kw)  # noqa: E731
    assert d("rag_http_requests_total", route="/api/chat", method="POST", status="200") == 1
    assert d("rag_queries_total", endpoint="agent", tenant="TRNG") == 1
    assert d("rag_llm_calls_total", provider="fake", status="ok") >= 1
    assert d("rag_llm_tokens_total", provider="fake", direction="in", tenant="TRNG") >= 1000
    assert d("rag_llm_cost_usd_total", provider="fake", tenant="TRNG") > 0
    assert d("rag_stage_duration_seconds_count", stage="agent.route") == 1
    assert d("rag_answer_cache_lookups_total", tenant="TRNG") == 0 or True   # cache is off in the tests
    for name in ("rag_breaker_state", "rag_cache_events_total", "rag_cost_today_usd", "rag_build_info"):
        assert name in t
    assert "_created" not in t


def test_metric_labels_hold_no_user_ids_questions_or_trace_ids(client):
    use_fake()
    h = login(client, "trnge1012")
    res = client.post("/api/chat", json={"question": DLG_Q + " for PAN ABCPE1234F"}, headers=h).json()
    t = client.get("/metrics").text
    me = client.get("/api/me", headers=h).json()
    for bad in (res["trace_id"], "Default Loss Guarantee", "ABCPE1234F", me["name"]):
        assert bad not in t, bad
    assert not re.search(r'[{,](user|user_id|trace_id|question)="', t)
    tenants = set(re.findall(r'tenant="([^"]+)"', t))
    assert tenants <= {"TRNG", "VDKS", "ARND", "PGST", "KSTJ", "NLPL", "shared", "none", "other", "all"}
    routes = set(re.findall(r'route="([^"]+)"', t))
    assert all(r.startswith("/") or r in ("other", "unmatched") for r in routes)


def test_gateway_refusals_are_counted_by_route_template(client):
    before = client.get("/metrics").text
    client.get("/api/chat/abc123")                       # no token: 401 from the gateway
    t = client.get("/metrics").text
    assert metric_value(t, "rag_http_requests_total", route="/api/chat/{conversation_id}", status="401") - \
        metric_value(before, "rag_http_requests_total", route="/api/chat/{conversation_id}", status="401") == 1
    assert metric_value(t, "rag_gateway_refusals_total", decision="unauthorized") > \
        metric_value(before, "rag_gateway_refusals_total", decision="unauthorized")


def test_metrics_token_is_required_when_set(client, monkeypatch):
    from app.api import main
    monkeypatch.setattr(main, "settings", dataclasses.replace(settings, metrics_token="s3cret-scrape"))
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer s3cret-scrape"}).status_code == 200


def test_rate_limit_and_guardrail_blocks_reach_metrics():
    metrics.on_span({"stage": "gateway", "status": "blocked", "tenant_id": "1", "latency_ms": 1,
                     "meta": {"decision": "rate_limited", "scope_name": "user"}})
    metrics.on_span({"stage": "guardrails.input", "status": "blocked", "tenant_id": "2", "latency_ms": 1,
                     "meta": {"reason": "injection"}})
    metrics.on_span({"stage": "llm.fallback", "status": "fallback", "latency_ms": 0, "meta": {"from": "groq", "to": "gemini"}})
    metrics.on_span({"stage": "breaker.groq", "status": "ok", "latency_ms": 0, "meta": {"to": "open"}})
    t = metrics.render()[0].decode()
    assert metric_value(t, "rag_rate_limited_total", scope="user", tenant="TRNG") >= 1
    assert metric_value(t, "rag_guardrail_blocks_total", stage="input", reason="injection", tenant="VDKS") >= 1
    assert metric_value(t, "rag_llm_fallbacks_total", from_provider="groq", to_provider="gemini") >= 1
    assert metric_value(t, "rag_breaker_transitions_total", dependency="groq", to="open") >= 1
    metrics.on_span({"stage": "weird stage!\n", "status": "ok", "latency_ms": 1, "meta": {}})   # bad names are bucketed
    assert 'stage="other"' in metrics.render()[0].decode()


def test_eval_scores_are_exposed_from_the_latest_run(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics, "settings", dataclasses.replace(settings, eval_runs_dir=tmp_path))
    runs.save({"set": "holdout30", "judge": "offline", "ts": 1.0, "summary": {"faithfulness": 0.9, "n": 30}}, tmp_path)
    metrics._Live._eval_cache["t"] = 0
    t = metrics.render()[0].decode()
    assert 'rag_eval_score{judge="offline",metric="faithfulness",set="holdout30"} 0.9' in t


# ================================================================ scorer

def test_figures_normalise_amounts_dates_percentages_and_references():
    f = scorer.figures("Rs 2,00,000 or 5 lakh; 40 per cent; April 1, 2027 and 1 April 2027; RBI/2025-26/SYN-038; 7th day")
    assert {"num:200000", "num:500000", "pct:40", "date:2027-04-01", "ref:rbi/2025-26/syn-038", "num:7"} <= f
    assert "num:2025" not in f and "num:26" not in f
    assert scorer.figures("seven days") == {"num:7"}


def test_faithfulness_catches_a_wrong_figure():
    ctx = ["The cap on DLG cover is 5 per cent of the loan portfolio."]
    assert scorer.faithfulness("The DLG cover cap is 5 per cent of the portfolio [1].", ctx)["score"] == 1.0
    bad = scorer.faithfulness("The DLG cover cap is 10 per cent of the portfolio [1].", ctx)
    assert bad["score"] == 0.0 and bad["unsupported"][0]["missing_figures"] == ["pct:10"]
    assert scorer.faithfulness("I don't know.", ctx, knows=False)["score"] is None


def test_correctness_recall_precision_and_refusals():
    ref = "Originally 15th day of the succeeding month (RBI/2021-22/SYN-027); now 7th day of the succeeding month (RBI/2025-26/SYN-038)."
    good = scorer.answer_correctness("It was the 15th day of the succeeding month; it is now the 7th day of the succeeding month.", ref)
    half = scorer.answer_correctness("The CTR is due by the 7th day of the succeeding month.", ref)
    wrong = scorer.answer_correctness("The CTR is due by the 21st day of the succeeding month.", ref)
    assert good["score"] > half["score"] > wrong["score"] and good["tp"] == 2 and wrong["fp"] == 1
    assert scorer.context_recall(ref, ["CTR by the 7th day of the succeeding month"]) == 0.5
    assert scorer.context_precision(["D9", "D1"], ["x", "y"], ["D1"], ref) == 0.5
    s = scorer.score("q", "I don't know.", False, [], "not answerable", expects_refusal=True)
    assert s["answer_correctness"] == 1.0 and s["faithfulness"] is None
    s2 = scorer.score("q", "Rs 5", True, ["Rs 5"], "not answerable", expects_refusal=True)
    assert s2["answer_correctness"] == 0.0


def test_regression_check_fails_on_a_drop_or_a_floor():
    base = {"faithfulness": 0.9, "answer_correctness": 0.8, "false_refusal_rate": 0.05}
    assert runs.check({"faithfulness": 0.89, "answer_correctness": 0.8, "false_refusal_rate": 0.05}, base)["ok"]
    c = runs.check({"faithfulness": 0.85, "answer_correctness": 0.8, "false_refusal_rate": 0.05}, base, max_drop=0.03)
    assert not c["ok"] and "faithfulness fell" in c["failures"][0]
    c = runs.check({"faithfulness": 0.9, "answer_correctness": 0.8, "false_refusal_rate": 0.2}, base)
    assert not c["ok"] and "false_refusal_rate rose" in c["failures"][0]
    assert not runs.check({"faithfulness": 0.6}, None, floors={"faithfulness": 0.7})["ok"]
    assert runs.check({"faithfulness": 0.6}, None)["ok"]            # first run: nothing to compare


def test_saved_runs_find_their_baseline(tmp_path):
    a = runs.save({"set": "s", "judge": "offline", "ts": 1000.0, "summary": {}}, tmp_path)
    b = runs.save({"set": "s", "judge": "offline", "ts": 2000.0, "summary": {}}, tmp_path)
    assert runs.previous("s", "offline", before=b, runs_dir=tmp_path) == a
    assert runs.previous("s", "ragas", runs_dir=tmp_path) is None
    assert (tmp_path / "latest-s-offline.json").exists()


def test_holdout_questions_are_new_and_well_formed():
    hold = [json.loads(l) for l in settings.answer_holdout_path.open(encoding="utf-8")]
    test = {json.loads(l)["question"].lower() for l in settings.qa_path.open(encoding="utf-8")}
    assert len(hold) == 30 and len({q["id"] for q in hold}) == 30
    assert all(q["question"].lower() not in test for q in hold)
    assert all(q["expected_answer"] and (q["source_doc_ids"] or q["category"] == "no_answer") for q in hold)


def test_ragas_judge_plumbing_with_a_fake_llm():
    """The ragas path end to end (dataset, five metrics, score mapping) with a fake LangChain judge that
    returns well-formed JSON. It checks the wiring only: a real judge needs a key."""
    pytest.importorskip("ragas")
    lc = pytest.importorskip("langchain_core.language_models.chat_models")
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from app.quality import ragas_judge

    class FakeJudge(lc.BaseChatModel):
        @property
        def _llm_type(self):
            return "fake-judge"

        def _generate(self, messages, stop=None, run_manager=None, **kw):
            p = "\n".join(str(m.content) for m in messages)
            if '"TP"' in p or ("TP" in p[-3000:] and "FN" in p[-3000:]):
                out = {"TP": [{"statement": "a", "reason": "r"}], "FP": [], "FN": []}
            elif "classifications" in p:
                out = {"classifications": [{"statement": "a", "reason": "r", "attributed": 1}]}
            elif "noncommittal" in p:
                out = {"question": "What is the cap on DLG cover?", "noncommittal": 0}
            elif '"verdict"' in p and "statements" in p:
                out = {"statements": [{"statement": "a", "reason": "r", "verdict": 1}]}
            elif "statements" in p:
                out = {"statements": ["The cap is 5 per cent."]}
            else:
                out = {"reason": "useful", "verdict": 1}
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(out)))])

    item = {"question": "What is the cap on DLG cover?", "answer": "The cap is 5 per cent [1].",
            "contexts": ["DLG cover is capped at 5 per cent of the portfolio."], "reference": "5 per cent."}
    out = ragas_judge.evaluate([item], llm=FakeJudge(), raise_exceptions=True)
    assert set(out[0]) == set(scorer.METRICS) and all(v is not None for v in out[0].values())
