"""Phase 2 tests: tables, BM25, fusion, reranker, exact-ID lookup, in-force prior.
Need the phase 2 index: run `python -m app.ingestion.ingest` first."""
import pytest

from app import rag
from app.config import settings
from app.embeddings import BM25SparseEncoder, bm25_tokens
from app.ingestion import parser as parser_mod
from app.ingestion.chunker import chunk_lines
from app.ingestion.parser import Line, parse_pdf, rows_to_markdown
from app.retrieval import retriever
from app.retrieval.ids import IdIndex, extract_ids, normalize
from app.retrieval.rerank import LexicalReranker

KYC_2025 = settings.docs_dir / "SYNDOC-095_KYC_MD_2025-08-23_know_your_customer_kyc_and_anti_money_laundering.pdf"


# ---------------------------------------------------------------- parsing and chunking

def test_pymupdf_finds_tables_and_drops_their_text():
    lines, n = parse_pdf(KYC_2025, backend="pymupdf")
    tables = [l for l in lines if l.kind == "table"]
    assert n == 14 and tables
    assert any(t.text.startswith("| Parameter | Prescribed value | Paragraph |") for t in tables)
    # a cell's text appears inside the table, not again as a loose text line
    assert not any(l.kind == "text" and l.text == "Prescribed value" for l in lines)


def test_auto_parser_falls_back_to_pymupdf_when_docling_fails(monkeypatch):
    monkeypatch.setattr(parser_mod, "docling_available", lambda: True)

    def boom(path):
        raise RuntimeError("no layout model")
    monkeypatch.setattr(parser_mod, "parse_pdf_docling", boom)
    lines, _ = parser_mod.parse_pdf(KYC_2025, backend="auto")
    assert parser_mod.parse_pdf.last_backend == "pymupdf+tables" and lines


def test_long_table_is_split_by_rows_with_header_repeated():
    md = rows_to_markdown([["Item", "Value"]] + [[f"row {i} " + "x" * 40, str(i)] for i in range(40)])
    lines = [Line("5. Limits", 1), Line("5.1 The limits are below.", 1), Line(md, 1, "table")]
    chunks = chunk_lines(lines, max_chars=600, min_chars=100)
    parts = [c for c in chunks if c.has_table]
    assert len(parts) > 2
    for c in parts:
        rows = [r for r in c.text.split("\n") if r.startswith("|")]
        assert rows[0] == "| Item | Value |" and rows[1].startswith("|---")
        assert c.paragraph == "5.1" or "5.1" in c.paragraphs


# ---------------------------------------------------------------- BM25 and fusion

def test_bm25_document_weights_saturate_and_queries_are_binary():
    enc = BM25SparseEncoder(avgdl=10)
    i1, v1 = enc.encode_document("loan " * 1)
    i5, v5 = enc.encode_document("loan " * 5 + "other words here")
    assert i1[0] in i5 and v5[i5.index(i1[0])] < 5 * v1[0]   # tf saturation
    qi, qv = enc.encode_query("loans and Loan")
    assert len(qi) == 1 and qv == [1.0]                      # plural folded, stop word gone
    assert bm25_tokens("RBI/2025-26/SYN-038")[:1] == ["rbi/2025-26/syn-038"]


def test_rrf_rewards_agreement():
    f = retriever.rrf({"dense": ["a", "b", "c"], "sparse": ["c", "a", "d"]}, k=60)
    assert max(f, key=f.get) == "a" and f["c"] > f["b"] and f["b"] > f["d"] - 1e-9


# ---------------------------------------------------------------- exact-ID lookup

def test_id_extraction_and_resolution():
    q = ("Compare RBI/2025-26/SYN-038, DoR.AML.BC.SYN-88/14.01.001/2014-15, SYN-DRAFT/DoR/KYC/2026-27 "
         "and Press Release: 2025-26/SYN-0219.")
    assert extract_ids(q) == ["RBI/2025-26/SYN-038", "DoR.AML.BC.SYN-88/14.01.001/2014-15",
                              "SYN-DRAFT/DoR/KYC/2026-27", "2025-26/SYN-0219"]
    assert extract_ids("SYNTHETIC DOCUMENT") == []
    cat = {"SYNDOC-095": {"doc_id": "SYNDOC-095", "ref_no": "RBI/2025-26/SYN-038", "dept_ref": "", "title": "KYC"},
           "SYNDOC-105": {"doc_id": "SYNDOC-105", "ref_no": "Press Release: 2025-26/SYN-0219", "dept_ref": "", "title": "PR"}}
    idx = IdIndex(cat, {normalize("DoR.AML.BC.SYN-88/14.01.001/2014-15"): ["SYNDOC-004"]})
    assert dict(idx.lookup(q)) == {"RBI/2025-26/SYN-038": ["SYNDOC-095"], "2025-26/SYN-0219": ["SYNDOC-105"]}
    unknown = dict(idx.unknown(q))
    assert unknown["DoR.AML.BC.SYN-88/14.01.001/2014-15"] == ["SYNDOC-004"]


def test_named_document_comes_first_with_its_title_page():
    r = retriever.retrieve("What is the subject of RBI/2025-26/SYN-038 and when was it issued?", 6)
    assert r.known_ids and r.hits[0].doc_id == "SYNDOC-095"
    assert any(h.doc_id == "SYNDOC-095" and h.payload["chunk_index"] == 0 for h in r.hits[:3])


def test_unknown_circular_is_refused_and_says_where_it_is_mentioned():
    a = rag.answer("What did circular DoR.AML.BC.SYN-88/14.01.001/2014-15 say about KYC?")
    assert not a["knows"] and a["retrieval"]["reason"] == "unknown_reference"
    assert "only mentioned in" in a["answer"] and a["citations"] == []
    b = rag.answer("What does RBI/2026-27/SYN-999 say?")
    assert not b["knows"] and "No document with reference RBI/2026-27/SYN-999" in b["answer"]


# ---------------------------------------------------------------- rerank and versions

def test_lexical_reranker_prefers_the_passage_with_the_terms():
    rr = LexicalReranker({"cooling": 2, "off": 5, "period": 50, "loan": 400}, 2000)
    good = {"text": "The cooling-off period for a loan shall be at least one day.", "context_header": ""}
    bad = {"text": "The loan agreement shall be in writing.", "context_header": ""}
    s = rr.score("What is the cooling-off period?", [bad, good], [0.02, 0.01])
    assert s[1] > s[0]


def test_in_force_version_ranks_first_for_todays_rule():
    q = ("As of December 27, 2026, what is the aggregate credit limit in a financial year for small "
         "accounts under the RBI Know Your Customer (KYC) and Anti-Money Laundering framework?")
    r = retriever.retrieve(q, 6)
    statuses = [h.payload["status"] for h in r.hits]
    first_old = next((i for i, s in enumerate(statuses) if s in ("superseded", "withdrawn")), 99)
    first_cur = next(i for i, h in enumerate(r.hits) if h.doc_id == "SYNDOC-095")
    assert first_cur < first_old


def test_history_question_turns_the_status_prior_off():
    assert retriever.is_history_question("What was the limit under the original 2022 Master Direction?")
    assert not retriever.is_history_question("As of today, what is the limit?")
    r = retriever.retrieve("What was the due date for the CTR under the original 2022 Master Direction on KYC?", 6)
    assert all(h.scores.get("prior", 0) == 0 for h in r.hits)
    assert "SYNDOC-004" in [h.doc_id for h in r.hits]


def test_dense_mode_is_phase_1_behaviour():
    r = retriever.retrieve("cooling-off period for digital loans", 6, mode="dense")
    assert r.mode == "dense" and len(r.hits) == 6 and "sparse" not in r.hits[0].scores


def test_api_ask_and_health():
    from fastapi.testclient import TestClient
    from app.api.main import app
    c = TestClient(app)
    h = c.get("/api/health").json()
    assert h["status"] == "ok" and h["index"]["schema"] >= 2 and h["retrieval"]["reranker"]["backend"]
    # phase 3: /api/ask needs a login
    tok = c.post("/api/auth/login", json={"username": "trnge1000", "password": "Demo@2026"}).json()["access_token"]
    a = c.post("/api/ask", json={"question": "What is the subject of RBI/2025-26/SYN-041?"},
               headers={"Authorization": f"Bearer {tok}"}).json()
    assert a["citations"] and a["retrieval"]["known_ids"] and a["retrieved"][0]["scores"]


def test_docling_document_to_lines(monkeypatch):
    """Runs our Docling conversion on a hand-built DoclingDocument (the layout models
    themselves need a download, so the converter is replaced)."""
    dc = pytest.importorskip("docling_core.types.doc")
    from types import SimpleNamespace
    doc = dc.DoclingDocument(name="t")
    doc.add_page(page_no=1, size=dc.Size(width=600, height=800))
    doc.add_page(page_no=2, size=dc.Size(width=600, height=800))
    prov = lambda p: dc.ProvenanceItem(page_no=p, bbox=dc.BoundingBox(l=0, t=0, r=1, b=1), charspan=(0, 1))
    doc.add_text(label=dc.DocItemLabel.TEXT, text="5.1 The limits are below.", prov=prov(1))
    cells = [dc.TableCell(text=t, start_row_offset_idx=r, end_row_offset_idx=r + 1,
                          start_col_offset_idx=c, end_col_offset_idx=c + 1)
             for r, row in enumerate([["Parameter", "Value"], ["Cooling-off period", "1 day"]])
             for c, t in enumerate(row)]
    doc.add_table(data=dc.TableData(num_rows=2, num_cols=2, table_cells=cells), prov=prov(2))
    monkeypatch.setattr(parser_mod, "_docling",
                        lambda: SimpleNamespace(convert=lambda path: SimpleNamespace(document=doc)))
    lines, n = parser_mod.parse_pdf_docling("x.pdf")
    assert n == 2
    assert lines[0] == Line("5.1 The limits are below.", 1, "text")
    assert lines[1].kind == "table" and lines[1].page == 2
    assert lines[1].text.split("\n")[2] == "| Cooling-off period | 1 day |"
