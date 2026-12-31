"""The live answer eval (scripts/eval_answers.py --live) and the held-out set of 120 questions.

No real model: providers are fakes that answer, rate-limit per minute or hit a daily quota on demand,
with the messages Groq sends ("... on tokens per minute (TPM) ... Please try again in 6.75s").
"""
from __future__ import annotations
import importlib.util, json, re
from pathlib import Path

import pytest

from app import resilience
from app.config import settings
from app.generation import factory
from app.llm import router as llm_router
from app.llm.providers import ChatOut, Provider

ROOT = Path(__file__).resolve().parent.parent


def _load_eval():
    spec = importlib.util.spec_from_file_location("eval_answers_mod", ROOT / "scripts" / "eval_answers.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RateLimitError(Exception):
    """Shaped like groq.RateLimitError: status_code 429 and Groq's message."""

    def __init__(self, msg):
        super().__init__(msg)
        self.status_code = 429


TPM = ("Error code: 429 - Rate limit reached for model `openai/gpt-oss-120b` in organization org_x service tier "
       "on_demand on tokens per minute (TPM): Limit 8000, Used 7600, Requested 1900. Please try again in 6.75s.")
RPD = ("Error code: 429 - Rate limit reached for model `openai/gpt-oss-120b` in organization org_x service tier "
       "on_demand on requests per day (RPD): Limit 100, Used 100, Requested 1. Please try again in 12m30.2s.")


class FakeGroq(Provider):
    def __init__(self, errors=None, text=None):
        self.name, self.model, self.fast_model = "groq", "openai/gpt-oss-120b", "openai/gpt-oss-20b"
        self.errors, self.calls, self.text = list(errors or []), 0, text

    def chat(self, system, user, max_tokens, json_mode, model):
        self.calls += 1
        if self.errors and model == self.model:   # the answer model is limited; fast-model calls (rewrites) are not
            e = self.errors.pop(0)
            if e is not None:
                raise e
        if self.text:
            return ChatOut(self.text, {"tokens_in": 100, "tokens_out": 20})
        first = user.split("[1] ", 1)[1].split("\n", 1)[1]     # a grounded answer: passage [1]'s first sentence
        return ChatOut(re.split(r"(?<=[.;])\s", first.strip())[0] + " [1]", {"tokens_in": 100, "tokens_out": 20})


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    resilience.reset()
    monkeypatch.setattr(resilience, "_sleep", lambda s: None)
    yield
    llm_router.set_models(None)
    factory.primary_generator.cache_clear()
    resilience.reset()


def use(p):
    llm_router.set_models(llm_router.ModelRouter([p]))
    factory.primary_generator.cache_clear()


def test_rate_limit_messages_are_classified():
    m = llm_router.rate_limit_info(RateLimitError(TPM))
    assert m["kind"] == "minute" and m["wait_s"] == pytest.approx(6.75)
    d = llm_router.rate_limit_info(RateLimitError(RPD))
    assert d["kind"] == "day" and d["wait_s"] == pytest.approx(750.2)
    wrapped = resilience.DependencyError("groq", RateLimitError(RPD), 1)
    wrapped.__cause__ = RateLimitError(RPD)
    assert llm_router.rate_limit_info(wrapped)["kind"] == "day"
    assert llm_router.rate_limit_info(TimeoutError("slow")) is None
    assert llm_router._retry_llm(RateLimitError(TPM)) and not llm_router._retry_llm(RateLimitError(RPD))


def test_recording_sees_each_provider_try_and_daily_quota_is_not_retried():
    g = FakeGroq(errors=[RateLimitError(RPD)] * 5)
    use(g)
    with llm_router.recording() as calls, pytest.raises(llm_router.AllModelsFailed):
        llm_router.models().chat("sys", "user", purpose="answer")
    assert g.calls == 1                      # a daily quota is not retried within the call
    assert calls[0]["rate_limit"]["kind"] == "day" and not calls[0]["ok"]
    g2 = FakeGroq(errors=[RateLimitError(TPM)], text="fine")
    use(g2)
    with llm_router.recording() as calls:
        out = llm_router.models().chat("sys", "user", purpose="answer")
    assert out.text == "fine" and g2.calls == 2 and [c["ok"] for c in calls] == [True]


def test_live_eval_asks_again_after_a_minute_limit_and_reports_the_model(monkeypatch):
    ev = _load_eval()
    monkeypatch.setattr(ev.time, "sleep", lambda s: None)
    # 1 + LLM_RETRIES tries in the router all rate-limited -> extractive fallback -> asked again, then answered
    g = FakeGroq(errors=[RateLimitError(TPM)] * (settings.llm_retries + 1))
    use(g)
    q = next(json.loads(l) for l in settings.holdout120_path.open(encoding="utf-8") if '"B021"' in l)
    res, calls, attempts = ev.ask_live(q, "agent", max_attempts=3)
    assert attempts == 2 and res["_live"] and res["_answered_by"].startswith("groq/")
    row = ev.make_row(q, res, calls, attempts)
    assert row["live_llm"] and row["llm_calls_seen"]["rate_limited"] >= 1


def test_live_eval_stops_on_a_daily_limit_and_resumes(monkeypatch):
    ev = _load_eval()
    monkeypatch.setattr(ev.time, "sleep", lambda s: None)
    ev.progress_path("t", "agent").unlink(missing_ok=True)     # EVAL_RUNS_DIR is a temp folder in the tests
    qs = [json.loads(l) for l in settings.holdout120_path.open(encoding="utf-8")][:3]
    use(FakeGroq())
    rows, finished = ev.answer_all("t", qs[:1], "agent", True, 0, 2, False, True)
    assert finished and len(rows) == 1 and rows[0]["live_llm"]
    use(FakeGroq(errors=[RateLimitError(RPD)] * 50))
    rows, finished = ev.answer_all("t", qs, "agent", True, 0, 2, True, True)
    assert not finished and len(rows) == 1                     # stopped at the 2nd question, nothing scored as fallback
    use(FakeGroq())
    rows, finished = ev.answer_all("t", qs, "agent", True, 0, 2, True, True)
    assert finished and [r["id"] for r in rows] == [q["id"] for q in qs] and all(r["live_llm"] for r in rows)
    ev.progress_path("t", "agent").unlink(missing_ok=True)


def test_summary_keeps_fallback_answers_out_of_the_model_metrics():
    ev = _load_eval()
    base = {"scores": {"expects_refusal": False, "refused": False, **{m: 1.0 for m in ev.scorer.METRICS}},
            "generator": "groq", "category": "versioning_current", "cost_usd": 0, "latency_ms": 1}
    bad = {**base["scores"], "answer_correctness": 0.0}
    rows = [dict(base, id="a", answered_by="groq/x", live_llm=True, scores_offline=base["scores"])] * 8 + \
           [dict(base, id="b", answered_by="extractive", live_llm=False, scores=bad, scores_offline=bad)] * 2
    run = ev.summarise("s", rows, "agent", "offline", None, True, 0.10)
    assert run["model_answers"] == 8 and run["fallback_answers"] == 2 and not run["valid_for_model_metrics"]
    assert run["summary_model"]["answer_correctness"] == 1.0 and run["summary"]["answer_correctness"] == 0.8


def test_holdout120_is_well_formed_and_new():
    qs = [json.loads(l) for l in settings.holdout120_path.open(encoding="utf-8")]
    assert len(qs) == 120 and len({q["id"] for q in qs}) == 120
    cats = {q["category"] for q in qs}
    assert {"no_answer", "versioning_current", "versioning_history", "versioning_future", "draft_vs_in_force",
            "supersession", "cross_document", "exact_id", "sql_plus_document", "permission", "follow_up"} <= cats
    old = [json.loads(l) for p in (settings.qa_path, settings.answer_holdout_path) for l in Path(p).open(encoding="utf-8")]
    oldq = {o["question"].strip().lower() for o in old}
    assert not any(q["question"].strip().lower() in oldq for q in qs)
    for q in qs:
        assert q["expected_answer"] and (q["source_doc_ids"] or q["category"] in ("no_answer", "permission"))


def test_holdout120_expected_answers_are_in_the_pdfs():
    spec = importlib.util.spec_from_file_location("check_eval_set", ROOT / "scripts" / "check_eval_set.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    qs = [json.loads(l) for l in settings.holdout120_path.open(encoding="utf-8")]
    docs, texts = mod.load_texts()
    assert mod.check(qs, docs, texts) == []


def test_judge_provider_choice(monkeypatch):
    pytest.importorskip("ragas")
    import dataclasses
    from app.quality import ragas_judge
    monkeypatch.setattr(ragas_judge, "_has", lambda m: True)
    both = dataclasses.replace(settings, groq_api_key="g", gemini_api_key="m", eval_judge_model="")
    monkeypatch.setattr(ragas_judge, "settings", both)
    monkeypatch.delenv("EVAL_JUDGE_PROVIDER", raising=False)
    assert ragas_judge.available() == (True, "gemini")          # auto: keep the judge off Groq's quota
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "groq")
    assert ragas_judge.available() == (True, "groq")
    monkeypatch.setattr(ragas_judge, "settings", dataclasses.replace(both, gemini_api_key=None))
    monkeypatch.setenv("EVAL_JUDGE_PROVIDER", "gemini")
    ok, why = ragas_judge.available()
    assert not ok and "GEMINI_API_KEY" in why
    assert ragas_judge.calls_estimate(10, ("faithfulness", "answer_correctness")) == 40


def test_paced_judge_scores_each_answer_and_survives_a_failure():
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
            elif '"verdict"' in p and "statements" in p:
                out = {"statements": [{"statement": "a", "reason": "r", "verdict": 1}]}
            elif "statements" in p:
                out = {"statements": ["The cap is 5 per cent."]}
            else:
                out = {"reason": "useful", "verdict": 1}
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(out)))])

    class Emb:
        def embed_documents(self, t):
            return [[1.0, 0.0] for _ in t]

        def embed_query(self, t):
            return [1.0, 0.0]

        async def aembed_documents(self, t):
            return self.embed_documents(t)

        async def aembed_query(self, t):
            return self.embed_query(t)

    item = {"question": "What is the cap on DLG cover?", "answer": "The cap is 5 per cent [1].",
            "contexts": ["DLG cover is capped at 5 per cent of the portfolio."], "reference": "5 per cent."}
    out, failed = ragas_judge.evaluate_paced([item, {**item, "contexts": None}], only=("faithfulness", "answer_correctness"),
                                             llm=FakeJudge(), embeddings=Emb(), progress=False)
    assert failed == 0 and len(out) == 2
    assert set(out[0]) == {"faithfulness", "answer_correctness"} and out[0]["faithfulness"] == 1.0
