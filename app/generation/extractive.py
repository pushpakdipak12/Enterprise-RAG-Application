"""No-LLM fallback: picks the sentences from the retrieved passages that best
match the question and returns them with citations. Used when GROQ_API_KEY is
not set or the LLM call fails, so the whole pipeline still runs end to end."""
from __future__ import annotations
import re

from ..embeddings import tokenize
from .base import Generator, GenResult

_SENT = re.compile(r"(?<=[.;?])\s+(?=[A-Z(Q\d])|\n")


class ExtractiveGenerator(Generator):
    name = "extractive"
    model = "sentence-overlap"

    def __init__(self, max_sentences: int = 2):
        self.max_sentences = max_sentences

    def generate(self, question: str, hits) -> GenResult:
        q = set(tokenize(question))
        cands = []
        for ci, h in enumerate(hits, 1):
            for s in _SENT.split(h.payload["text"]):
                s = s.strip()
                if len(s) < 25:
                    continue
                if len(s) > 320:  # flattened tables make very long 'sentences'
                    s = s[:320].rsplit(' ', 1)[0] + ' …'
                toks = set(tokenize(s))
                overlap = len(q & toks) / (len(q) or 1)
                # small bonus for sentences with figures, and for higher-ranked passages
                score = overlap + (0.05 if re.search(r"\d", s) else 0) + 0.02 * (len(hits) - ci)
                cands.append((score, ci, s))
        cands.sort(key=lambda c: -c[0])
        picked, cited = [], []
        for score, ci, s in cands:
            if len(picked) == self.max_sentences:
                break
            if s not in (p for p, _ in picked):
                picked.append((s, ci))
                if ci not in cited:
                    cited.append(ci)
        if not picked:
            return GenResult("", [], self.name, self.model, knows=False)
        body = " ".join(f"{s} [{ci}]" for s, ci in picked)
        return GenResult(f"Most relevant passages (no LLM configured): {body}",
                         cited, self.name, self.model)
