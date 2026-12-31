from __future__ import annotations
import re
from dataclasses import dataclass, field

DONT_KNOW = "I don't know. I couldn't find this in the indexed documents."


@dataclass
class GenResult:
    answer: str
    cited: list[int] = field(default_factory=list)  # 1-based indexes into the context chunks
    backend: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)
    knows: bool = True


def clean_answer(text: str) -> str:
    """Some models (GPT-OSS) write citations as 【3, 1】 or 〔3〕 and use Markdown bold.
    Turn those into the plain [3, 1] form the app parses, and drop the ** marks."""
    text = re.sub(r"[【〔［]\s*(\d{1,2}(?:\s*[,，]\s*\d{1,2})*)\s*[】〕］]",
                  lambda m: "[" + re.sub(r"\s*[,，]\s*", ", ", m.group(1)) + "]", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\s+([.,;:])", r"\1", text)  # "day [3, 1] ." -> "day [3, 1]."
    return text.strip()


_CITE = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")


def parse_citations(text: str, n_ctx: int) -> list[int]:
    seen: list[int] = []
    for grp in _CITE.findall(text):
        for x in grp.split(","):
            i = int(x)
            if 1 <= i <= n_ctx and i not in seen:
                seen.append(i)
    return seen


class Generator:
    name = "base"
    model = ""

    def generate(self, question: str, hits: list) -> GenResult:  # hits: list[retriever.Hit]
        raise NotImplementedError
