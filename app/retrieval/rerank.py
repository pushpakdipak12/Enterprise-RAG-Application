"""Rerankers: score (question, passage) pairs on the fused candidate list.

- cross-encoder (`RERANKER=cross-encoder`, or `auto` when the model loads): a small
  ONNX cross-encoder through fastembed (default Xenova/ms-marco-MiniLM-L-6-v2, 80 MB,
  downloaded from Hugging Face on first use). Scores are passed through a sigmoid, 0..1.
- lexical (the offline fallback): IDF-weighted share of the question's terms found in the
  passage (header included), share of the question's word pairs found, and the fused rank.
  Also 0..1. It needs no download, so tests and this sandbox use it.
"""
from __future__ import annotations
import json, logging, math
from pathlib import Path

from ..embeddings import bm25_tokens

log = logging.getLogger(__name__)

# words that carry no topic in this corpus' questions
_QWORDS = set("""what which whom whose when where how many much does did is are was were per
under rbi reserve bank india framework direction directions master as of december 27 2026 today
now currently time minimum maximum""".split())


def _passage(p: dict) -> str:
    return f"{p.get('context_header', '')}\n{p['text']}"


class LexicalReranker:
    name = "lexical"
    model = "idf-coverage"
    default_min = 0.35

    def __init__(self, df: dict[str, int] | None = None, n_docs: int = 1):
        self.df, self.n = df or {}, max(n_docs, 1)

    @classmethod
    def load(cls, path: Path) -> "LexicalReranker":
        if not Path(path).exists():
            return cls()
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["df"], d["n"])

    def idf(self, t: str) -> float:
        return math.log(1 + (self.n - self.df.get(t, 0) + 0.5) / (self.df.get(t, 0) + 0.5))

    def score(self, question: str, payloads: list[dict], fused: list[float]) -> list[float]:
        q = [t for t in bm25_tokens(question) if t not in _QWORDS]
        qset = list(dict.fromkeys(q))
        qpairs = set(zip(q, q[1:]))
        total = sum(self.idf(t) for t in qset) or 1.0
        top = max(fused) if fused else 1.0
        out = []
        for p, f in zip(payloads, fused):
            toks = bm25_tokens(_passage(p))
            tset, pairs = set(toks), set(zip(toks, toks[1:]))
            cov = sum(self.idf(t) for t in qset if t in tset) / total
            big = len(qpairs & pairs) / len(qpairs) if qpairs else 0.0
            out.append(round(0.6 * cov + 0.25 * big + 0.15 * (f / top if top else 0), 4))
        return out


class CrossEncoderReranker:
    name = "cross-encoder"
    default_min = 0.05  # starting guess; check it with scripts/eval_retrieval.py

    def __init__(self, model: str):
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        self.model = model
        from ..config import settings
        self._m = TextCrossEncoder(model_name=model, cache_dir=settings.model_cache_dir or None)

    def score(self, question: str, payloads: list[dict], fused: list[float]) -> list[float]:
        logits = list(self._m.rerank(question, [_passage(p)[:2000] for p in payloads], batch_size=32))
        return [round(1 / (1 + math.exp(-x)), 4) for x in logits]


class NoReranker:
    name = "none"
    model = "fused-rank"
    default_min = 0.0

    def score(self, question, payloads, fused):
        top = max(fused) if fused else 1.0
        return [f / top for f in fused]


def build_reranker(backend: str, model: str, df_path: Path):
    if backend in ("auto", "cross-encoder"):
        try:
            return CrossEncoderReranker(model)
        except Exception as e:
            if backend == "cross-encoder":
                raise
            log.warning("cross-encoder %s unavailable (%s); using the lexical reranker", model, e)
    if backend == "none":
        return NoReranker()
    return LexicalReranker.load(df_path)
