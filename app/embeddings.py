"""Pluggable embedders.

- fastembed: a small local ONNX model (default BAAI/bge-small-en-v1.5, 384 dims).
  Downloads the model from Hugging Face the first time.
- hash: an offline fallback with no model download. Words, number tokens
  (e.g. "syn-041", "8.3") and word pairs are hashed into a fixed-size vector,
  weighted by IDF learned from the corpus at ingestion time. It is a keyword
  retriever in vector form: good on exact terms, weak on paraphrases.

The backend used at ingestion is recorded in data/index_meta.json, and the
query side always loads the same backend, so vectors stay compatible.
"""
from __future__ import annotations
import hashlib, json, logging, math, re
from collections import Counter
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9]+(?:[./-][a-z0-9]+)*")
_STOP = set("""a an and are as at be been being by can could do does for from had has have how
i if in into is it its may might more must no not of on or our shall should so such than that the
their them then there these they this those to under up upon was were what when where which while who
whom why will with within would you your re res""".split())


def tokenize(text: str) -> list[str]:
    toks = []
    for t in _TOKEN.findall(text.lower()):
        if t in _STOP:
            continue
        toks.append(t)
        if any(c in t for c in "./-"):  # also index the parts: "rbi/2025-26/syn-041" -> "syn", "041"
            toks.extend(p for p in re.split(r"[./-]", t) if p and p not in _STOP)
    return toks


def _features(text: str) -> Counter:
    toks = tokenize(text)
    feats = Counter(toks)
    feats.update(f"{a}_{b}" for a, b in zip(toks, toks[1:]))
    return feats


def _bucket(feat: str, dim: int) -> tuple[int, float]:
    h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
    return h % dim, (1.0 if (h >> 63) & 1 else -1.0)


class HashEmbedder:
    name = "hash"

    def __init__(self, dim: int = 4096, idf: dict[str, float] | None = None):
        self.dim = dim
        self.idf = idf or {}
        self.default_idf = max(self.idf.values()) if self.idf else 1.0
        self.model = f"hash-tfidf-{dim}"

    def fit(self, texts: list[str]) -> "HashEmbedder":
        df = Counter()
        for t in texts:
            df.update(set(_features(t)))
        n = len(texts)
        self.idf = {f: math.log((1 + n) / (1 + c)) + 1.0 for f, c in df.items()}
        self.default_idf = math.log(1 + n) + 1.0
        return self

    def _vec(self, text: str) -> list[float]:
        v = np.zeros(self.dim, dtype=np.float32)
        for f, tf in _features(text).items():
            i, sign = _bucket(f, self.dim)
            v[i] += sign * (1.0 + math.log(tf)) * self.idf.get(f, self.default_idf)
        n = np.linalg.norm(v)
        return (v / n if n else v).tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def save(self, path: Path):
        path.write_text(json.dumps({"dim": self.dim, "idf": self.idf}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "HashEmbedder":
        d = json.loads(path.read_text(encoding="utf-8"))
        return cls(d["dim"], d["idf"])


class FastEmbedEmbedder:
    name = "fastembed"

    def __init__(self, model: str):
        from fastembed import TextEmbedding
        self.model = model
        from .config import settings
        # phase 7: MODEL_CACHE_DIR (the Docker image's /models volume) keeps the download between restarts
        self._m = TextEmbedding(model, cache_dir=settings.model_cache_dir or None)
        self.dim = len(next(iter(self._m.embed(["dimension probe"]))))

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._m.passage_embed(texts, batch_size=64)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._m.query_embed([text]))).tolist()


def build_embedder(backend: str, model: str, corpus: list[str], data_dir: Path):
    """For ingestion: create the embedder (fitting the hash IDF on the corpus)."""
    if backend in ("auto", "fastembed"):
        try:
            return FastEmbedEmbedder(model)
        except Exception as e:
            if backend == "fastembed":
                raise
            log.warning("fastembed unavailable (%s); falling back to the offline hash embedder", e)
    emb = HashEmbedder().fit(corpus)
    emb.save(data_dir / "hash_idf.json")
    return emb


def load_embedder(meta: dict, data_dir: Path):
    """For queries: load exactly the embedder the index was built with."""
    if meta["embed_backend"] == "fastembed":
        return FastEmbedEmbedder(meta["embed_model"])
    return HashEmbedder.load(data_dir / "hash_idf.json")


# ---------------------------------------------------------------- sparse (BM25)

def _stem(t: str) -> str:
    """Tiny plural folding for the sparse side ("loans" -> "loan", "policies" -> "policy")."""
    if len(t) > 4 and t.isalpha():
        if t.endswith("ies"):
            return t[:-3] + "y"
        if t.endswith("s") and not t.endswith(("ss", "us", "is")):
            return t[:-1]
    return t


def bm25_tokens(text: str) -> list[str]:
    return [_stem(t) for t in tokenize(text)]


def _term_id(term: str) -> int:
    return int.from_bytes(hashlib.blake2b(term.encode(), digest_size=4).digest(), "little") & 0x7FFFFFFF


class BM25SparseEncoder:
    """BM25 as Qdrant sparse vectors.

    Documents get the BM25 term-frequency part, tf * (k1 + 1) / (tf + k1 * (1 - b + b * len / avgdl)),
    and Qdrant multiplies in the IDF itself (sparse vector `modifier=IDF`), so the IDF always
    matches what is in the collection, also after more documents are added. Queries are
    the bag of their unique terms with weight 1. Term ids are stable hashes of the tokens,
    so no vocabulary file is needed. Works offline; no model download.
    """
    name = "bm25"

    def __init__(self, avgdl: float = 150.0, k1: float = 1.2, b: float = 0.75):
        self.avgdl, self.k1, self.b = avgdl, k1, b

    def fit(self, texts: list[str]) -> "BM25SparseEncoder":
        lens = [len(bm25_tokens(t)) for t in texts]
        self.avgdl = sum(lens) / max(len(lens), 1)
        return self

    def encode_document(self, text: str) -> tuple[list[int], list[float]]:
        toks = bm25_tokens(text)
        tf = Counter(toks)
        norm = self.k1 * (1 - self.b + self.b * len(toks) / self.avgdl)
        weights: dict[int, float] = {}
        for t, f in tf.items():
            i = _term_id(t)
            weights[i] = weights.get(i, 0.0) + f * (self.k1 + 1) / (f + norm)
        return list(weights), list(weights.values())

    def encode_query(self, text: str) -> tuple[list[int], list[float]]:
        ids = sorted({_term_id(t) for t in bm25_tokens(text)})
        return ids, [1.0] * len(ids)

    def to_meta(self) -> dict:
        return {"sparse_backend": self.name, "avgdl": self.avgdl, "k1": self.k1, "b": self.b}

    @classmethod
    def from_meta(cls, meta: dict) -> "BM25SparseEncoder":
        return cls(meta.get("avgdl", 150.0), meta.get("k1", 1.2), meta.get("b", 0.75))
