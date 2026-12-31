"""The ragas judge: the same five metrics computed by the ragas library with an LLM as judge.

    pip install ragas langchain-groq            # Groq as judge (GROQ_API_KEY)
    pip install ragas langchain-google-genai    # or Gemini as judge (GEMINI_API_KEY)

ragas metrics used (legacy names, ragas 0.2-0.4):
    faithfulness                          Faithfulness
    answer_relevance                      ResponseRelevancy (needs embeddings: the app's own embedder)
    context_precision                     LLMContextPrecisionWithReference
    context_recall                        LLMContextRecall
    answer_correctness                    AnswerCorrectness
"no answer" and permission questions are not sent to the judge: a refusal is scored by rule, as in
the offline scorer. The judge model is EVAL_JUDGE_MODEL, else GROQ_MODEL (or GEMINI_MODEL).

Which provider judges: EVAL_JUDGE_PROVIDER = auto | gemini | groq. auto takes Gemini when its key and
langchain-google-genai are there, else Groq. A judge makes many calls per answer (faithfulness 2,
answer relevance 1-3, context precision 1 per retrieved chunk, context recall 1, answer correctness 2), so
judging with the same Groq model that wrote the answers uses up its daily quota fast; judging with
Gemini (or another Groq model, EVAL_JUDGE_MODEL) keeps the two apart. Pacing: EVAL_JUDGE_WORKERS
parallel calls (default 1), EVAL_JUDGE_RETRIES retries with ragas's backoff (default 8, waits up to
EVAL_JUDGE_MAX_WAIT_S), and evaluate_paced() judges one answer at a time with a pause in between.
The prompts go to the provider: they hold the questions, the answers and the retrieved passages
(synthetic data here; check your data policy before judging real bank data with an outside model).
"""
from __future__ import annotations
import math, os, warnings

# ragas sends usage telemetry by default; keep the eval's data (questions, answers) in-house
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")

from ..config import settings

NAME_MAP = {"faithfulness": "faithfulness", "answer_relevancy": "answer_relevance",
            "llm_context_precision_with_reference": "context_precision", "context_recall": "context_recall",
            "answer_correctness": "answer_correctness"}


def _has(mod: str) -> bool:
    try:
        __import__(mod)
        return True
    except ImportError:
        return False


def available() -> tuple[bool, str]:
    if not _has("ragas"):
        return False, "ragas is not installed (pip install ragas)"
    want = (os.getenv("EVAL_JUDGE_PROVIDER") or "auto").strip().lower()
    gem = bool(settings.gemini_api_key) and _has("langchain_google_genai")
    groq = bool(settings.groq_api_key) and _has("langchain_groq")
    if want == "gemini":
        return (True, "gemini") if gem else (False, "EVAL_JUDGE_PROVIDER=gemini needs GEMINI_API_KEY and "
                                                    "pip install langchain-google-genai")
    if want == "groq":
        return (True, "groq") if groq else (False, "EVAL_JUDGE_PROVIDER=groq needs GROQ_API_KEY and pip install langchain-groq")
    if gem:
        return True, "gemini"
    if groq:
        return True, "groq"
    if not (settings.groq_api_key or settings.gemini_api_key):
        return False, "no GROQ_API_KEY or GEMINI_API_KEY for the judge"
    return False, "install langchain-google-genai (or langchain-groq) for the judge"


def judge_model_name(provider: str | None = None) -> str:
    provider = provider or available()[1]
    if settings.eval_judge_model:
        return settings.eval_judge_model
    return settings.gemini_model if provider == "gemini" else settings.groq_model


def calls_estimate(n_answers: int, only: tuple[str, ...] | None = None, chunks: int = 6) -> int:
    per = {"faithfulness": 2, "answer_relevance": 1, "context_precision": chunks, "context_recall": 1,
           "answer_correctness": 2}
    return n_answers * sum(v for k, v in per.items() if not only or k in only)


def judge_llm(provider: str | None = None):
    """A LangChain chat model for the judge."""
    provider = provider or available()[1]
    if provider == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=settings.eval_judge_model or settings.groq_model, api_key=settings.groq_api_key,
                        temperature=0, timeout=settings.llm_timeout_s * 2, max_retries=_retries())
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=settings.eval_judge_model or settings.gemini_model,
                                      google_api_key=settings.gemini_api_key, temperature=0, max_retries=_retries())
    raise RuntimeError(f"no judge provider ({provider})")


def _retries() -> int:
    return int(os.getenv("EVAL_JUDGE_RETRIES", "8"))


class AppEmbeddings:
    """LangChain-style embeddings over the app's own embedder (fastembed bge-small, or the hash one)."""

    def __init__(self):
        from ..embeddings import load_embedder
        from ..retrieval import retriever
        self.e = load_embedder(retriever.index_info(), settings.data_dir)   # the index's own embedder

    def embed_documents(self, texts):
        return [list(map(float, v)) for v in self.e.embed_documents(list(texts))]

    def embed_query(self, text):
        return list(map(float, self.e.embed_query(text)))

    async def aembed_documents(self, texts):
        return self.embed_documents(texts)

    async def aembed_query(self, text):
        return self.embed_query(text)


def evaluate(items: list[dict], llm=None, embeddings=None, show_progress: bool = False,
             raise_exceptions: bool = False, only: tuple[str, ...] | None = None) -> list[dict]:
    """items: {question, answer, contexts, reference}. Returns one dict of the five metrics per item
    (None where ragas gave NaN). only=("faithfulness",) scores just those (live samples have no reference)."""
    from ragas import EvaluationDataset, evaluate as r_eval
    from ragas.dataset_schema import SingleTurnSample
    from ragas.run_config import RunConfig
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.llms import LangchainLLMWrapper
        from ragas.metrics import (AnswerCorrectness, Faithfulness, LLMContextPrecisionWithReference,
                                   LLMContextRecall, ResponseRelevancy)
        lw = LangchainLLMWrapper(llm or judge_llm())
        ew = LangchainEmbeddingsWrapper(embeddings or AppEmbeddings())
        metrics = [Faithfulness(), ResponseRelevancy(), LLMContextPrecisionWithReference(), LLMContextRecall(),
                   AnswerCorrectness()]
        if only:
            metrics = [m for m in metrics if NAME_MAP.get(m.name) in only]
    ds = EvaluationDataset(samples=[SingleTurnSample(user_input=it["question"], response=it["answer"] or "",
                                                     retrieved_contexts=list(it.get("contexts") or [""]),
                                                     reference=it.get("reference") or "") for it in items])
    res = r_eval(ds, metrics=metrics, llm=lw, embeddings=ew, show_progress=show_progress, raise_exceptions=raise_exceptions,
                 run_config=RunConfig(timeout=int(settings.llm_timeout_s * 4), max_retries=_retries(),
                                      max_wait=int(os.getenv("EVAL_JUDGE_MAX_WAIT_S", "60")),
                                      max_workers=int(os.getenv("EVAL_JUDGE_WORKERS", "1"))))
    out = []
    for row in res.scores:   # one dict of metric name -> value per sample
        d = {}
        for k, v in row.items():
            name = NAME_MAP.get(k)
            if name:
                d[name] = None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 4)
        out.append(d)
    return out


def evaluate_paced(items: list[dict], only: tuple[str, ...] | None = None, pause_s: float = 0.0, llm=None,
                   embeddings=None, progress: bool = True) -> tuple[list[dict | None], int]:
    """Judge one answer at a time with `pause_s` seconds in between, so a free-tier judge isn't flooded.
    A failure (after ragas's own retries) leaves that answer's scores as None instead of stopping the run.
    Returns (scores per item, number of failed items)."""
    import time
    llm = llm or judge_llm()
    embeddings = embeddings or AppEmbeddings()
    out, failed = [], 0
    for i, it in enumerate(items, 1):
        try:
            out.append(evaluate([it], llm=llm, embeddings=embeddings, only=only)[0])
        except Exception as e:  # keep going: one bad answer shouldn't lose the others
            out.append(None)
            failed += 1
            if progress:
                print(f"    judge failed on answer {i}: {type(e).__name__}: {str(e)[:160]}", flush=True)
        if progress and i % 10 == 0:
            print(f"    judged {i}/{len(items)}", flush=True)
        if pause_s and i < len(items):
            time.sleep(pause_s)
    return out, failed
