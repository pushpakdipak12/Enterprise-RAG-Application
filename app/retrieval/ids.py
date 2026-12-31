"""Exact reference-number lookup.

Questions often name a circular by its number ("RBI/2025-26/SYN-038",
"DoR.AML.BC.SYN-88/14.01.001/2014-15", "SYN-DRAFT/DoR/KYC/2026-27",
"Press Release: 2025-26/SYN-0219", "SYNDOC-095"). Vector search treats those as
noise, so before searching we look them up:

- known: the number is a document's ref_no, dept_ref or doc_id in the catalog
  -> that document's chunks are searched directly and put first.
- unknown: the number isn't any document in the corpus. If it only appears inside
  other documents (e.g. in a list of repealed circulars) we know where, and the
  pipeline can say the circular itself isn't indexed instead of guessing.
"""
from __future__ import annotations
import json, re
from functools import lru_cache
from pathlib import Path

# anything with SYN- or SYNDOC- in it, with its prefixes: RBI/2025-26/SYN-038, DoR.AML.BC.SYN-88/14.01.001/2014-15
ID_PATTERN = re.compile(r"[\w./:-]*SYN(?:-|DOC-)[\w./:-]*")
_TRAIL = ".,;:/-)"


def normalize(ref: str) -> str:
    r = re.sub(r"\s+", "", ref.lower())
    r = re.sub(r"^pressrelease:", "", r)
    return r.strip(_TRAIL)


def extract_ids(text: str) -> list[str]:
    seen, out = set(), []
    for m in ID_PATTERN.findall(text or ""):
        raw = m.strip(_TRAIL)
        n = normalize(raw)
        if len(n) >= 6 and n not in seen:
            seen.add(n)
            out.append(raw)
    return out


class IdIndex:
    def __init__(self, catalog: dict[str, dict], mentions: dict[str, list[str]] | None = None):
        self.known: dict[str, str] = {}
        self.labels = {d["doc_id"]: f"{d['ref_no']} ({d['title']})" for d in catalog.values()}
        for d in catalog.values():
            for ref in (d.get("ref_no"), d.get("dept_ref"), d.get("doc_id")):
                if ref:
                    self.known[normalize(ref)] = d["doc_id"]
        self.mentions = mentions or {}  # normalized id -> doc_ids whose text mentions it

    def resolve(self, raw: str) -> list[str]:
        n = normalize(raw)
        if n in self.known:
            return [self.known[n]]
        hits = {d for k, d in self.known.items() if k.endswith("/" + n) or n.endswith("/" + k)}
        return sorted(hits)[:3]

    def lookup(self, question: str) -> list[tuple[str, list[str]]]:
        """[(id as written, [doc_ids])] for ids that are documents in the corpus."""
        return [(raw, ds) for raw in extract_ids(question) if (ds := self.resolve(raw))]

    def unknown(self, question: str) -> list[tuple[str, list[str]]]:
        """[(id as written, [doc_ids that mention it])] for ids that are not documents."""
        return [(raw, self.mentions.get(normalize(raw), [])) for raw in extract_ids(question)
                if not self.resolve(raw)]


def build_mentions(chunks: list[dict]) -> dict[str, list[str]]:
    """chunks: payload dicts with doc_id and text -> normalized id -> doc_ids mentioning it."""
    out: dict[str, set] = {}
    for p in chunks:
        for raw in extract_ids(p["text"]):
            out.setdefault(normalize(raw), set()).add(p["doc_id"])
    return {k: sorted(v) for k, v in out.items()}


@lru_cache(maxsize=1)
def get_index(catalog_path: str, mentions_path: str, _mtime: float = 0.0) -> IdIndex:
    from ..ingestion.catalog import load_catalog
    mp = Path(mentions_path)
    mentions = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}
    return IdIndex(load_catalog(Path(catalog_path)), mentions)


def default_index() -> IdIndex:
    from ..config import settings
    mp = settings.id_index_path
    return get_index(str(settings.catalog_path), str(mp), mp.stat().st_mtime if mp.exists() else 0.0)
