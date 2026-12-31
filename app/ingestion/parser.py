"""PDF -> clean lines with page numbers, keeping tables as tables.

Two parsers, picked with PDF_PARSER:
- docling (`PDF_PARSER=docling`, or `auto` when Docling is installed): layout model with
  TableFormer table structure. Needs `pip install docling`; the first run downloads its
  models from Hugging Face.
- pymupdf (the fallback, and what `auto` uses without Docling): PyMuPDF text, plus
  PyMuPDF's own table finder (`page.find_tables()`, ruled tables). Text inside a table's
  box is dropped from the text stream and the table is emitted once, as Markdown rows.

Both return the same thing: a list of Line(text, page, kind), where kind is "text" or
"table". A table is one Line whose text is the Markdown table (header row first), so the
chunker can keep it whole and repeat the header when it has to split it.
"""
from __future__ import annotations
import logging, os, re
from dataclasses import dataclass
from pathlib import Path

import pymupdf

log = logging.getLogger(__name__)

# running header/footer lines printed on every page of the synthetic corpus
_BOILERPLATE = [
    re.compile(r"^SYNTHETIC DOCUMENT - generated for RAG testing only"),
    re.compile(r"^Page \d+$"),
    re.compile(r"^\S.*\|\s+SYNDOC-\d+\s+\|\s+Synthetic test document$"),
]


@dataclass
class Line:
    text: str
    page: int            # 1-based
    kind: str = "text"   # "text" | "table"


def _keep(t: str) -> bool:
    return bool(t) and not any(p.search(t) for p in _BOILERPLATE)


def _clean_cell(c) -> str:
    return re.sub(r"\s+", " ", str(c or "").replace("<br>", " ")).strip()


def rows_to_markdown(rows: list[list]) -> str:
    rows = [[_clean_cell(c) for c in r] for r in rows if any(_clean_cell(c) for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    md = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(md)


# ---------------------------------------------------------------- PyMuPDF

def _inside(b, box, tol: float = 2.0) -> bool:
    x0, y0, x1, y1 = b
    return x0 >= box.x0 - tol and y0 >= box.y0 - tol and x1 <= box.x1 + tol and y1 <= box.y1 + tol


def parse_pdf_pymupdf(path: Path, tables: bool = True) -> tuple[list[Line], int]:
    lines: list[Line] = []
    with pymupdf.open(path) as doc:
        n_pages = len(doc)
        for pno, page in enumerate(doc, 1):
            items: list[tuple[float, float, Line]] = []
            boxes = []
            # find_tables is slow; it only finds ruled tables, so skip pages with no drawn lines
            if tables and page.get_drawings():
                for tab in page.find_tables().tables:
                    md = rows_to_markdown(tab.extract())
                    if md:
                        boxes.append(pymupdf.Rect(tab.bbox))
                        items.append((boxes[-1].y0, boxes[-1].x0, Line(md, pno, "table")))
            for block in page.get_text("dict")["blocks"]:
                for ln in block.get("lines", []):
                    t = "".join(s["text"] for s in ln["spans"]).strip()
                    if not _keep(t) or any(_inside(ln["bbox"], b) for b in boxes):
                        continue
                    items.append((ln["bbox"][1], ln["bbox"][0], Line(t, pno)))
            # reading order: top to bottom; lines on the same baseline left to right
            items.sort(key=lambda it: (round(it[0], 0), it[1]))
            lines.extend(it[2] for it in items)
    return lines, n_pages


# ---------------------------------------------------------------- Docling

_docling_converter = None


def _docling():
    global _docling_converter
    if _docling_converter is None:
        from docling.document_converter import DocumentConverter  # optional dependency
        _docling_converter = DocumentConverter()
    return _docling_converter


def parse_pdf_docling(path: Path) -> tuple[list[Line], int]:
    from docling_core.types.doc import TableItem, TextItem
    doc = _docling().convert(str(path)).document
    lines: list[Line] = []
    for item, _level in doc.iterate_items():
        page = item.prov[0].page_no if getattr(item, "prov", None) else (lines[-1].page if lines else 1)
        if isinstance(item, TableItem):
            md = rows_to_markdown([[cell.text for cell in row] for row in item.data.grid])
            if md:
                lines.append(Line(md, page, "table"))
        elif isinstance(item, TextItem):
            for t in item.text.splitlines():
                t = t.strip()
                if _keep(t):
                    lines.append(Line(t, page))
    return lines, len(doc.pages)


# ---------------------------------------------------------------- entry point

def docling_available() -> bool:
    try:
        import docling  # noqa: F401
        return True
    except Exception:
        return False


def parse_pdf(path: Path, backend: str | None = None, tables: bool = True) -> tuple[list[Line], int]:
    """Return the document's lines (boilerplate removed) and its page count.
    The parser actually used is left in `parse_pdf.last_backend`."""
    backend = (backend or os.getenv("PDF_PARSER", "auto")).lower()
    if backend == "docling" or (backend == "auto" and docling_available()):
        try:
            out = parse_pdf_docling(path)
            parse_pdf.last_backend = "docling"
            return out
        except Exception as e:
            if backend == "docling":
                raise
            log.warning("Docling failed on %s (%s); using PyMuPDF", Path(path).name, e)
    parse_pdf.last_backend = "pymupdf+tables" if tables else "pymupdf"
    return parse_pdf_pymupdf(path, tables)


parse_pdf.last_backend = None
