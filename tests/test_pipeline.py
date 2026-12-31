"""Smoke tests. Need an index: run `python -m app.ingestion.ingest` first.

    python -m pytest -q tests
"""
from types import SimpleNamespace


from app import rag
from app.generation import factory
from app.generation.base import parse_citations
from app.generation.groq_llm import GroqGenerator
from app.ingestion.chunker import chunk_lines
from app.ingestion.parser import Line


def test_chunker_tracks_paragraphs_and_pages():
    lines = [Line("Chapter II - Governance", 1), Line("4. Board Approved Policy", 1),
             Line("4.1 The Board shall approve a policy.", 1), Line("4.2 The policy shall be", 1),
             Line("reviewed annually.", 2)]
    ch = chunk_lines(lines)
    assert len(ch) == 1
    assert ch[0].section == "Chapter II - Governance"
    assert ch[0].paragraphs == ["4", "4.1", "4.2"] and ch[0].pages == [1, 2]


def test_parse_citations():
    assert parse_citations("A [2]. B [1, 3]. C [9].", 4) == [2, 1, 3]


def test_answer_has_citations_and_trace():
    r = rag.answer("What is the subject of RBI/2025-26/SYN-038 and when was it issued?")
    assert r["knows"] and r["trace_id"]
    assert r["citations"][0]["doc_id"] == "SYNDOC-095"
    assert {"doc_id", "title", "page", "paragraph"} <= set(r["citations"][0])


def test_off_topic_question_says_dont_know():
    r = rag.answer("What is the capital of France?")
    assert not r["knows"] and r["citations"] == []
    assert r["answer"].startswith("I don't know")


class _FakeCompletions:
    def __init__(self, text=None, exc=None):
        self.text, self.exc = text, exc

    def create(self, **kw):
        if self.exc:
            raise self.exc
        assert "[1]" in kw["messages"][1]["content"]  # context passages are numbered
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.text))],
                               usage=SimpleNamespace(prompt_tokens=900, completion_tokens=40))


def _fake_groq(monkeypatch, **kw):
    g = GroqGenerator.__new__(GroqGenerator)
    g.model = "fake-model"
    g._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions(**kw)))
    monkeypatch.setattr(factory, "primary_generator", lambda: g)
    monkeypatch.setattr(rag, "primary_generator", lambda: g)


def test_groq_path_maps_citations(monkeypatch):
    _fake_groq(monkeypatch, text="The cap is 5 per cent of the portfolio [2].")
    r = rag.answer("What is the cap on Default Loss Guarantee cover for digital lending?")
    assert r["generator"]["backend"] == "groq"
    assert [c["n"] for c in r["citations"]] == [2]


def test_groq_failure_falls_back_to_extractive(monkeypatch):
    _fake_groq(monkeypatch, exc=TimeoutError("no answer in 30s"))
    r = rag.answer("What is the cap on Default Loss Guarantee cover for digital lending?")
    assert r["generator"]["backend"] == "extractive" and r["citations"]
