"""Corrective retrieval (CRAG): grade what retrieval returned, and if it isn't good enough,
rewrite the query and retrieve again, at most CRAG_MAX_RETRIES more times.

  grade      every retrieved chunk gets a relevance grade 0..1
               lexical (no key): IDF-weighted share of the question's content words found in the
               chunk and its header, plus the share of its word pairs; the same IDF as BM25
               llm (key set):   the model marks each chunk relevant or not (one call per attempt)
  verdict    correct    at least one chunk graded >= CRAG_GOOD
             incorrect  best grade < CRAG_BAD, or retrieval refused for low relevance
             ambiguous  in between
  rewrite    attempt 2: keywords: drop question words, spell out abbreviations, add the rule the
                        knowledge graph matches (its parameter text and the reference number of the
                        circular that sets it, which turns on the exact-ID lookup)
             attempt 3: broaden: the topic's name and the in-force Master Direction of the topic
             with a key, the model writes the rewrite and these are the fallback
  stop       verdict correct, the attempt cap, or a refusal that retrying can't fix (unknown
             reference number, a circular the role may not read, no access)
  refine     on the chosen attempt, chunks graded below CRAG_BAD are dropped before generation
"""
from __future__ import annotations
import re
from functools import lru_cache

from ..config import settings
from ..embeddings import bm25_tokens
from .llm import agent_llm

FINAL_REASONS = {"unknown_reference", "not_permitted", "no_access", "superseded_reference"}
_QWORDS = set("""what which whom whose when where how many much does did is are was were per under rbi
reserve bank india framework direction directions master as of december 27 2026 today now currently
time tell me please about the a an of for to in on and or""".split())
ABBREV = {
    "kyc": "Know Your Customer", "aml": "Anti-Money Laundering", "ctr": "Cash Transaction Report",
    "str": "Suspicious Transaction Report", "upi": "Unified Payments Interface", "ppi": "Prepaid Payment Instrument",
    "nbfc": "non-banking financial company", "dl": "digital lending", "dla": "digital lending app",
    "lsp": "lending service provider", "kfs": "Key Fact Statement", "apr": "annual percentage rate",
    "psl": "priority sector lending", "cic": "credit information company", "io": "Internal Ombudsman",
    "fmr": "fraud monitoring return", "dlg": "default loss guarantee", "ucb": "urban co-operative bank",
    "sfb": "small finance bank", "rto": "Recovery Time Objective", "rpo": "Recovery Point Objective",
    "emi": "equated monthly instalment", "mclr": "marginal cost of funds based lending rate",
}


@lru_cache(maxsize=1)
def _idf():
    from ..retrieval.rerank import LexicalReranker
    return LexicalReranker.load(settings.data_dir / "bm25_df.json")


def _passage(p: dict) -> str:
    return f"{p.get('context_header', '')} {p.get('title', '')}\n{p.get('text', '')}"


def lexical_grades(question: str, payloads: list[dict]) -> list[float]:
    r = _idf()
    q = [t for t in bm25_tokens(question) if t not in _QWORDS]
    qset = list(dict.fromkeys(q))
    qpairs = set(zip(q, q[1:]))
    total = sum(r.idf(t) for t in qset) or 1.0
    out = []
    for p in payloads:
        toks = bm25_tokens(_passage(p))
        tset, pairs = set(toks), set(zip(toks, toks[1:]))
        cov = sum(r.idf(t) for t in qset if t in tset) / total
        big = len(qpairs & pairs) / len(qpairs) if qpairs else cov
        out.append(round(0.7 * cov + 0.3 * big, 4))
    return out


GRADE_SYSTEM = ("You grade retrieved passages for a question about banking regulations. For each numbered "
                "passage say whether it contains information that helps answer the question. "
                'Reply as JSON: {"relevant": [true, false, ...]} with one entry per passage.')


def grade(question: str, payloads: list[dict]) -> tuple[list[float], str]:
    """(grades, grader name)."""
    if not payloads:
        return [], "none"
    llm = agent_llm() if settings.crag_grader in ("auto", "llm") else None
    if llm is not None:
        try:
            body = "\n\n".join(f"[{i}] {p.get('title', '')}: {p.get('text', '')[:700]}" for i, p in enumerate(payloads, 1))
            rel = llm.json(GRADE_SYSTEM, f"Question: {question}\n\nPassages:\n{body}", 120)["relevant"]
            if len(rel) == len(payloads):
                return [0.9 if bool(x) else 0.1 for x in rel], "llm"
        except Exception:
            pass
    return lexical_grades(question, payloads), "lexical"


def verdict(grades: list[float], refused_reason: str | None) -> str:
    if refused_reason in FINAL_REASONS:
        return "refused"
    if not grades or refused_reason == "low_relevance":
        return "incorrect"
    best = max(grades)
    if best >= settings.crag_good:
        return "correct"
    if best < settings.crag_bad:
        return "incorrect"
    return "ambiguous"


def keywords(question: str) -> str:
    toks = re.findall(r"[A-Za-z0-9][\w./:-]*", question)
    kept = []
    for t in toks:
        lo = t.lower()
        if lo in _QWORDS:
            continue
        kept.append(t)
        if lo in ABBREV and ABBREV[lo].lower() not in question.lower():
            kept.append(ABBREV[lo])
    return " ".join(kept)


REWRITE_SYSTEM = ("The search for this question over banking circulars returned weak results. Rewrite it as a "
                  "better search query: keep reference numbers, figures and dates exactly, spell out "
                  "abbreviations, add the likely regulatory terms. Previous queries are listed. "
                  'Reply as JSON: {"query": "..."}')


def rewrite(question: str, attempt: int, previous: list[str], pr) -> tuple[str, str, dict]:
    """(new query, method, info). attempt is the number of the attempt about to run (2, 3, ...)."""
    llm = agent_llm()
    if llm is not None:
        try:
            q = llm.json(REWRITE_SYSTEM, f"Question: {question}\nPrevious queries: {previous}", 120)["query"].strip()
            if q and q not in previous:
                return q, "llm", {}
        except Exception:
            pass
    from . import kg
    info = {}
    g = kg.backend()
    rule, score = kg.match_rule(g, pr, question)
    if attempt <= 2:
        q = keywords(question)
        if rule:
            tl = kg.rule_timeline(g, pr, rule)
            ref = (tl["current"] or (tl["future"] or [{}])[0] or {}).get("doc", {}).get("ref_no")
            q += f" {rule['parameter']}" + (f" {ref}" if ref else "")
            info = {"graph_rule": rule["fact_key"], "graph_ref": ref}
        method = "keywords+graph" if rule else "keywords"
    else:
        topic = rule["topic"] if rule else None
        if not topic:
            # the topic whose name shares most words with the question
            qt = set(re.findall(r"[a-z]+", question.lower()))
            best = max((n for n in g.nodes.values() if n.get("label") == "Topic"),
                       key=lambda n: len(qt & set(re.findall(r"[a-z]+", n["name"].lower()))), default=None) \
                if hasattr(g, "nodes") else None
            topic = best["code"] if best else None
        md = None
        if topic:
            ins = [d for d in g.topic_docs(pr, topic) if d.get("kind") == "MD" and d.get("status") == "in_force"]
            md = ins[0] if ins else None
            name = next((n["name"] for n in getattr(g, "nodes", {}).values()
                         if n.get("label") == "Topic" and n.get("code") == topic), topic)
            q = f"{keywords(question)} {name}" + (f" {md['ref_no']}" if md else "")
        else:
            q = keywords(question)
        method = "broaden+topic" if topic else "broaden"
        info = {"topic": topic, "graph_ref": md["ref_no"] if md else None}
    q = re.sub(r"\s+", " ", q).strip()
    if q in previous:
        q = q + " regulation requirement"
    return q, method, info
