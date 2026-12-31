"""Offline answer scorer: RAGAS-style metrics with no model, no network and no NLI.

It runs anywhere (this sandbox, CI without keys) and is fast enough to score live answers. It is
an approximation of RAGAS, built on two signals that matter most for regulatory answers:

    figures        amounts (Rs 2,00,000 = 200000, 5 lakh = 500000), percentages, dates (any common
                   format -> ISO), durations and other numbers, and reference numbers (RBI/2025-26/SYN-038)
    content words  lower-cased words of 3+ letters, minus stop words, crude plural folding

A statement is supported by a text when every figure in it appears in the text and at least
`min_coverage` of its content words do. On that:

    faithfulness        share of the answer's statements supported by the passages and facts it was given
                        (None for a refusal or an answer with no checkable statement)
    answer_relevance    share of the question's key words and figures that the answer addresses
                        (0 for a refusal of an answerable question)
    context_precision   average precision of the ranked context: a chunk is relevant when it comes from an
                        expected source document, or holds most of the reference answer's figures
    context_recall      share of the reference answer's statements supported by the context
    answer_correctness  0.75 x statement F1 against the reference (covered reference statements are true
                        positives, missed ones false negatives, answer statements that give a figure of a kind
                        the reference gives (an amount, a date...) but not the reference's are false positives)
                        + 0.25 x cosine similarity of the word-and-figure bags
For "no answer" and permission questions the right result is a refusal: answer_correctness is 1 when
the system refused and 0 when it answered; the other metrics don't apply (None).

What it can't do: judge paraphrase with no shared words, number words beyond "one".."thirty",
or a negation ("not 7 days") - the ragas judge (ragas_judge.py) handles those when a key is set.
"""
from __future__ import annotations
import math, re
from collections import Counter
from dataclasses import dataclass, field

STOP = set("""a an the and or but if then than that this these those there their them they it its of on in at to for
from by with without within into onto over under about above below between after before during upto up down out
is are was were be been being has have had do does did done can could shall should will would may might must not no
nor so such as per each any all both either neither more most less least other another same own only also very just
what which who whom whose when where why how whether i you he she we my your our his her me us
tell say says said give gives given please list name state explain describe show today now currently current
rbi reserve bank india indian master direction directions circular framework rules rule under
originally original earlier initially previously later now today currently presently become becomes became force""".split())
REFUSAL = re.compile(r"^\s*(i\s+(don'?t|do not|can'?t|cannot)\s+(know|answer|give)|not answerable|sorry)", re.I)
NUM_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split())}
NUM_WORDS.update({"thirty": 30, "twenty-one": 21, "twenty-four": 24, "forty-five": 45, "sixty": 60, "ninety": 90})
MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}
MON = r"(january|february|march|april|may|june|july|august|september|october|november|december)"

RX_REF = re.compile(r"(?<![\w/.-])[\w.&/-]*SYN-\d+(?:/[\d.]+/\d{4}-\d{2})?|\bSYNDOC-\d+\b", re.I)
# "(set by RBI/2025-26/SYN-038)" in a reference answer says where the figure comes from; an answer that
# gives the right figure without repeating the reference number is still right
RX_ATTRIB = re.compile(r"\((?:set by|per|see|under)?\s*[^()]*SYN-\d+[^()]*\)", re.I)
RX_DATE_MDY = re.compile(rf"\b{MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
RX_DATE_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{MON},?\s+(\d{{4}})\b", re.I)
RX_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
RX_FY = re.compile(r"\b(\d{4})-(\d{2})\b")
RX_MONEY = re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d+)?)\s*(lakh|lakhs|crore|crores)?", re.I)
RX_UNIT = re.compile(r"\b([\d,]+(?:\.\d+)?)\s*(lakh|lakhs|crore|crores)\b", re.I)
RX_PCT = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:%|per\s*cent|percent)", re.I)
RX_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:st|nd|rd|th)?(?![\w])")
RX_WORDNUM = re.compile(r"\b(" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r")\b", re.I)
RX_CIT = re.compile(r"\[\d+\]")
RX_WORD = re.compile(r"[a-z][a-z-]{2,}")
MULT = {"lakh": 1e5, "lakhs": 1e5, "crore": 1e7, "crores": 1e7}


def _num(s: str) -> str:
    v = float(s.replace(",", ""))
    return str(int(v)) if v == int(v) else f"{v:g}"


def figures(text: str) -> set[str]:
    """Normalised figures in a text (see the module docstring)."""
    t = text or ""
    out: set[str] = set()
    for m in RX_REF.finditer(t):
        out.add("ref:" + re.sub(r"\s+", "", m.group(0)).lower())
    t = RX_REF.sub(" ", t)
    for rx, order in ((RX_DATE_MDY, "mdy"), (RX_DATE_DMY, "dmy")):
        for m in rx.finditer(t):
            if order == "mdy":
                mo, d, y = MONTHS[m.group(1).lower()], int(m.group(2)), int(m.group(3))
            else:
                d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
            out.add(f"date:{y:04d}-{mo:02d}-{d:02d}")
        t = rx.sub(" ", t)
    for m in RX_DATE_ISO.finditer(t):
        out.add(f"date:{m.group(1)}-{m.group(2)}-{m.group(3)}")
    t = RX_DATE_ISO.sub(" ", t)
    for m in RX_FY.finditer(t):
        out.add(f"fy:{m.group(1)}-{m.group(2)}")
    t = RX_FY.sub(" ", t)
    for m in RX_MONEY.finditer(t):
        v = float(m.group(1).replace(",", "") or 0) * MULT.get((m.group(2) or "").lower(), 1)
        out.add("num:" + _num(str(v)))
    t = RX_MONEY.sub(" ", t)
    for m in RX_UNIT.finditer(t):
        out.add("num:" + _num(str(float(m.group(1).replace(",", "")) * MULT[m.group(2).lower()])))
    t = RX_UNIT.sub(" ", t)
    for m in RX_PCT.finditer(t):
        out.add("pct:" + _num(m.group(1)))
    t = RX_PCT.sub(" ", t)
    for m in RX_NUM.finditer(t):
        try:
            out.add("num:" + _num(m.group(1)))
        except ValueError:
            pass
    for m in RX_WORDNUM.finditer(t):
        out.add("num:" + str(NUM_WORDS[m.group(1).lower()]))
    return out


def _fold(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def words(text: str) -> set[str]:
    t = RX_REF.sub(" ", (text or "").lower())
    return {_fold(w.strip("-")) for w in RX_WORD.findall(t) if w.strip("-") not in STOP and len(w.strip("-")) >= 3}


def word_bag(text: str) -> Counter:
    t = RX_REF.sub(" ", (text or "").lower())
    return Counter(_fold(w.strip("-")) for w in RX_WORD.findall(t) if w.strip("-") not in STOP)


_LEAD = re.compile(r"^(from the (documents|knowledge graph|database)|from your bank's data|answer|in force|"
                   r"most relevant passages \(no llm configured\))\s*:\s*", re.I)


def statements(text: str) -> list[str]:
    """Split an answer or a reference into checkable statements."""
    t = RX_CIT.sub("", text or "")
    t = re.sub(r"\s*\n+\s*[-*\u2022]?\s*", "\n", t)
    parts = []
    for line in t.split("\n"):
        line = _LEAD.sub("", line.strip())
        # sentence ends (not inside "Rs. 5", "No. 3", "e.g.", decimals) and semicolons
        for p in re.split(r"(?<=[.!?])\s+(?=[A-Z(])|;\s+", line):
            p = _LEAD.sub("", p.strip(" .;"))
            if p:
                parts.append(p)
    # a question copied from an FAQ ("How much can be loaded?") states nothing
    return [p for p in parts if not p.rstrip().endswith("?") and (figures(p) or len(words(p)) >= 3)]


def is_refusal(answer: str, knows: bool | None = True) -> bool:
    return knows is False or bool(REFUSAL.match(answer or ""))


@dataclass
class Support:
    supported: bool
    coverage: float
    missing_figures: list = field(default_factory=list)


def support(statement: str, text_words: set, text_figs: set, min_coverage: float = 0.6) -> Support:
    sw, sf = words(statement), figures(statement)
    cov = (len(sw & text_words) / len(sw)) if sw else 1.0
    miss = sorted(sf - text_figs)
    return Support(not miss and cov >= min_coverage, round(cov, 3), miss)


def faithfulness(answer: str, contexts: list[str], knows: bool | None = True, min_coverage: float = 0.6) -> dict:
    if is_refusal(answer, knows):
        return {"score": None, "claims": 0, "unsupported": [], "reason": "refusal"}
    ctx = "\n".join(contexts or [])
    cw, cf = words(ctx), figures(ctx)
    st = statements(answer)
    if not st:
        return {"score": None, "claims": 0, "unsupported": [], "reason": "no checkable statement"}
    res = [(s, support(s, cw, cf, min_coverage)) for s in st]
    ok = sum(r.supported for _, r in res)
    return {"score": round(ok / len(res), 4), "claims": len(res),
            "unsupported": [{"statement": s[:200], "coverage": r.coverage, "missing_figures": r.missing_figures}
                            for s, r in res if not r.supported]}


def answer_relevance(question: str, answer: str, knows: bool | None = True) -> float:
    if is_refusal(answer, knows):
        return 0.0
    qw, qf = words(question), figures(question)
    # a date in the question is usually "as of <today>", not something the answer must repeat
    qf = {f for f in qf if not f.startswith("date:")}
    aw, af = words(answer), figures(answer)
    total = len(qw) + len(qf)
    if not total:
        return 1.0
    return round((len(qw & aw) + len(qf & af)) / total, 4)


def context_precision(ctx_doc_ids: list[str], contexts: list[str], expected_docs: list[str], reference: str) -> float | None:
    if not contexts:
        return 0.0
    rf = {f for f in figures(reference) if not f.startswith("ref:")}
    exp = set(expected_docs or [])
    rel = []
    for i, c in enumerate(contexts):
        d = ctx_doc_ids[i] if i < len(ctx_doc_ids) else None
        hit = (d in exp) if d else False
        if not hit and rf:
            cf = figures(c)
            hit = len(rf & cf) >= max(1, math.ceil(len(rf) / 2))
        rel.append(hit)
    if not any(rel):
        return 0.0
    ap, found = 0.0, 0
    for k, r in enumerate(rel, 1):
        if r:
            found += 1
            ap += found / k
    return round(ap / found, 4)


def context_recall(reference: str, contexts: list[str], min_coverage: float = 0.5) -> float | None:
    st = reference_statements(reference)
    if not st:
        return None
    ctx = "\n".join(contexts or [])
    cw, cf = words(ctx), figures(ctx)
    return round(sum(support(s, cw, cf, min_coverage).supported for s in st) / len(st), 4)


def cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def reference_statements(reference: str) -> list[str]:
    return statements(RX_ATTRIB.sub("", reference or ""))


def answer_correctness(answer: str, reference: str, knows: bool | None = True, min_coverage: float = 0.5) -> dict:
    if is_refusal(answer, knows):
        return {"score": 0.0, "tp": 0, "fp": 0, "fn": len(reference_statements(reference)), "semantic": 0.0}
    ref_st = reference_statements(reference) or [reference]
    aw, af = words(answer), figures(answer)
    tp = sum(support(s, aw, af, min_coverage).supported for s in ref_st)
    fn = len(ref_st) - tp
    rfig = figures(RX_ATTRIB.sub("", reference or ""))
    rkinds = {f.split(":")[0] for f in rfig} - {"ref"}
    fp = 0  # answer statements that give a figure of a kind the reference gives, but not the reference's
    for s in statements(answer):
        sf = {f for f in figures(s) if not f.startswith("ref:")}
        if sf and ({f.split(":")[0] for f in sf} & rkinds) and not (sf & rfig):
            fp += 1
    f1 = tp / (tp + 0.5 * (fp + fn)) if tp else 0.0
    sem = cosine(word_bag(answer) + Counter(figures(answer)), word_bag(reference) + Counter(rfig))
    return {"score": round(0.75 * f1 + 0.25 * sem, 4), "tp": tp, "fp": fp, "fn": fn, "semantic": round(sem, 4)}


REFUSAL_CATEGORIES = {"no_answer", "permission"}


def score(question: str, answer: str, knows: bool, contexts: list[str], reference: str | None = None,
          expected_docs: list[str] | None = None, ctx_doc_ids: list[str] | None = None,
          expects_refusal: bool = False) -> dict:
    """All metrics for one answer. Without a reference only faithfulness and relevance are scored."""
    refused = is_refusal(answer, knows)
    if expects_refusal:
        return {"faithfulness": None, "answer_relevance": None, "context_precision": None, "context_recall": None,
                "answer_correctness": 1.0 if refused else 0.0, "refused": refused, "expects_refusal": True}
    f = faithfulness(answer, contexts, knows)
    out = {"faithfulness": f["score"], "claims": f["claims"], "unsupported": f["unsupported"],
           "answer_relevance": answer_relevance(question, answer, knows), "refused": refused, "expects_refusal": False}
    if reference is not None:
        ac = answer_correctness(answer, reference, knows)
        out.update({"context_precision": context_precision(ctx_doc_ids or [], contexts, expected_docs or [], reference),
                    "context_recall": context_recall(reference, contexts),
                    "answer_correctness": ac["score"], "correctness_detail": {k: v for k, v in ac.items() if k != "score"}})
    return out


METRICS = ("faithfulness", "answer_relevance", "context_precision", "context_recall", "answer_correctness")


def aggregate(rows: list[dict]) -> dict:
    """Mean of each metric over the questions where it applies, plus refusal behaviour."""
    out: dict = {"n": len(rows)}
    for m in METRICS:
        vals = [r["scores"][m] for r in rows if r["scores"].get(m) is not None]
        out[m] = round(sum(vals) / len(vals), 4) if vals else None
        out[f"{m}_n"] = len(vals)
    ref = [r for r in rows if r["scores"].get("expects_refusal")]
    ans = [r for r in rows if not r["scores"].get("expects_refusal")]
    out["refusal_accuracy"] = round(sum(r["scores"]["refused"] for r in ref) / len(ref), 4) if ref else None
    out["false_refusal_rate"] = round(sum(r["scores"]["refused"] for r in ans) / len(ans), 4) if ans else None
    return out
