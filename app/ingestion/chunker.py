"""Structure-aware chunking.

The documents are numbered the way RBI directions are: "Chapter II - ...",
"8. Technology and Data Requirements", "8.3 REs shall ...", FAQ items "Q12.".
We split the text into units at those markers, so each chunk knows its
section and paragraph numbers, then pack small units together and split
long ones at sentence boundaries.

Tables (Line.kind == "table", Markdown rows from the parser) are kept as units of
their own: never split mid-row, and when a table is longer than a chunk it is split
by rows with the header row repeated in every part.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

from .parser import Line

_CHAPTER = re.compile(r"^((?:Chapter|Annex|Annexure|Appendix|Schedule) [IVXLC\d]+)\s*[-:]\s*(.+)$")
_SUBPARA = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,3})\s+\S")      # 8.3 REs shall
_PARA = re.compile(r"^(\d{1,2})\.\s+\S")                          # 8. Heading / 1. Please refer
_FAQ = re.compile(r"^(Q\d{1,3})\.\s+\S")                           # Q12. Can an RE ...
_FAQ_SECTION = re.compile(r"^([A-H])\.\s+([A-Z][^.]{2,80})$")     # A. General
_SENT_SPLIT = re.compile(r"(?<=[.;:?])\s+(?=[A-Z(\"'])")


@dataclass
class Unit:
    text: str
    page: int
    pages: set[int]
    section: str | None
    paragraph: str | None
    is_table: bool = False


@dataclass
class Chunk:
    text: str
    page: int                  # page where the chunk starts
    pages: list[int]
    section: str | None
    paragraphs: list[str] = field(default_factory=list)
    has_table: bool = False

    @property
    def paragraph(self) -> str | None:
        return self.paragraphs[0] if self.paragraphs else None


def _join(parts: list[str]) -> str:
    out = ""
    for p in parts:
        if not out:
            out = p
        elif out.endswith("-") and not out.endswith(" -"):
            out = out + p           # hyphenated line break
        else:
            out = out + " " + p
    return re.sub(r"\s+", " ", out).strip()


def to_units(lines: list[Line]) -> list[Unit]:
    units: list[Unit] = []
    section: str | None = None
    buf: list[str] = []
    cur_para: str | None = None
    start_page = lines[0].page if lines else 1
    pages: set[int] = set()

    def flush():
        nonlocal buf, pages
        if buf:
            units.append(Unit(_join(buf), start_page, pages or {start_page}, section, cur_para))
        buf, pages = [], set()

    for ln in lines:
        t = ln.text
        if getattr(ln, "kind", "text") == "table":
            # a table belongs to the paragraph it appears under, as a unit of its own
            flush()
            units.append(Unit(t, ln.page, {ln.page}, section, cur_para, is_table=True))
            start_page = ln.page
            continue
        m_ch = _CHAPTER.match(t)
        m_sec = _FAQ_SECTION.match(t)
        m = _SUBPARA.match(t) or _FAQ.match(t) or _PARA.match(t)
        if m_ch or m_sec:
            flush()
            section = f"{m_ch.group(1)} - {m_ch.group(2)}" if m_ch else f"{m_sec.group(1)}. {m_sec.group(2)}"
            cur_para, start_page = None, ln.page
            continue
        if m:
            flush()
            cur_para, start_page = m.group(1), ln.page
        if not buf:
            start_page = ln.page
        buf.append(t)
        pages.add(ln.page)
    flush()
    return units


def _split_table(u: Unit, max_chars: int) -> list[Unit]:
    rows = u.text.split("\n")
    head, body = rows[:2], rows[2:]
    out, cur = [], list(head)
    for r in body:
        if len(cur) > 2 and len("\n".join(cur + [r])) > max_chars:
            out.append(cur); cur = list(head)
        cur.append(r)
    out.append(cur)
    return [Unit("\n".join(p), u.page, u.pages, u.section, u.paragraph, True) for p in out]


def _split_long(u: Unit, max_chars: int) -> list[Unit]:
    if len(u.text) <= max_chars:
        return [u]
    if u.is_table:
        return _split_table(u, max_chars)
    sents = _SENT_SPLIT.split(u.text)
    out, cur = [], ""
    for s in sents:
        while len(s) > max_chars:  # pathological sentence (e.g. a flattened table)
            if cur:
                out.append(cur); cur = ""
            out.append(s[:max_chars]); s = s[max_chars:]
        if cur and len(cur) + 1 + len(s) > max_chars:
            out.append(cur); cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return [Unit(t, u.page, u.pages, u.section, u.paragraph) for t in out]


def chunk_lines(lines: list[Line], max_chars: int = 1200, min_chars: int = 250) -> list[Chunk]:
    units = [p for u in to_units(lines) for p in _split_long(u, max_chars)]
    chunks: list[Chunk] = []
    cur: Chunk | None = None
    for u in units:
        fits = cur is not None and len(cur.text) + 1 + len(u.text) <= max_chars
        same_section = cur is not None and cur.section == u.section
        # pack small neighbours together, but start a new chunk at a new section
        # once the current one is big enough to stand on its own
        if cur is not None and fits and (same_section or len(cur.text) < min_chars):
            cur.text += "\n" + u.text
            cur.pages = sorted(set(cur.pages) | u.pages)
            if u.paragraph and u.paragraph not in cur.paragraphs:
                cur.paragraphs.append(u.paragraph)
            cur.has_table = cur.has_table or u.is_table
        else:
            if cur:
                chunks.append(cur)
            cur = Chunk(u.text, u.page, sorted(u.pages), u.section,
                        [u.paragraph] if u.paragraph else [], u.is_table)
    if cur:
        chunks.append(cur)
    return chunks
