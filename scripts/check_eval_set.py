"""Check a question set against the corpus PDFs before it is used for evaluation.

    python scripts/check_eval_set.py                          # tests/data/holdout120.jsonl
    python scripts/check_eval_set.py tests/data/holdout120.jsonl --against-existing

For every question:
  - each source_doc_id exists (shared catalog or a tenant's private catalog)
  - each `evidence` string is in the text of the source PDFs ("SYNDOC-095::text" = in that PDF);
    whitespace and case are ignored, so table cells split over lines still match
  - every reference number in the expected answer (RBI/..., SYN-FAQ/..., SYN-DRAFT/..., tenant refs)
    is a real document, except in no_answer questions, which name refs that must not exist
  - no_answer: `absent` strings appear in no PDF at all; `only_in` strings appear only in the listed PDFs
  - tier is "restricted" when any source document is restricted
--against-existing also lists questions whose words overlap a lot with the 128-question test set or the
30-question held-out set (word Jaccard >= 0.55), so a near-copy can't slip in.
Exit code 1 when any check fails.
"""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402

RX_REF = re.compile(r"RBI/\d{4}-\d{2}/SYN-\d+|SYN-FAQ/[A-Z]+/\d{4}/V\d+|SYN-DRAFT/[A-Za-z]+/[A-Z]+/\d{4}-\d{2}|"
                    r"\b[A-Z]{4}/[A-Z]+/[A-Z]+-[A-Z]+/\d{4}-\d{2}\b")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def load_texts() -> tuple[dict, dict]:
    import pymupdf
    docs, texts = {}, {}
    cat = json.loads(settings.catalog_path.read_text(encoding="utf-8"))["documents"]
    for d in cat:
        docs[d["doc_id"]] = d
        p = settings.docs_dir.parent / d["file"]
        with pymupdf.open(p) as pdf:
            texts[d["doc_id"]] = norm("\n".join(pg.get_text() for pg in pdf))
    tcat = json.loads(settings.tenant_catalog_path.read_text(encoding="utf-8"))["documents"]
    for d in tcat:
        docs[d["doc_id"]] = d
        p = settings.tenant_docs_dir / d.get("file", f"{d['doc_id'].split('-')[0]}/{d['doc_id']}.pdf")
        if not p.exists():
            p = next(settings.tenant_docs_dir.rglob(f"{d['doc_id']}.pdf"))
        with pymupdf.open(p) as pdf:
            texts[d["doc_id"]] = norm("\n".join(pg.get_text() for pg in pdf))
    return docs, texts


def words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", s.lower()))


def check(qs: list[dict], docs: dict, texts: dict) -> list[str]:
    refs = {norm(d.get("ref_no", "")) for d in docs.values()}
    problems = []
    for q in qs:
        qid, src = q["id"], q.get("source_doc_ids") or []
        for d in src:
            if d not in docs:
                problems.append(f"{qid}: unknown source doc {d}")
        pool = " ".join(texts.get(d, "") for d in src)
        for ev in q.get("evidence") or []:
            doc, _, s = ev.partition("::") if "::" in ev else ("", "", ev)
            hay = texts.get(doc, "") if doc else pool
            if norm(s) not in hay:
                problems.append(f"{qid}: evidence not found in {doc or '+'.join(src)}: {s[:80]!r}")
        if q["category"] != "no_answer":
            for r in RX_REF.findall(q.get("expected_answer", "")):
                if norm(r) not in refs:
                    problems.append(f"{qid}: expected answer names {r}, which is not a document in the corpus")
        for s in q.get("absent") or []:
            hits = [d for d, t in texts.items() if re.search(r"(?<![a-z0-9])" + re.escape(norm(s)) + r"(?![a-z0-9])", t)]
            if hits:
                problems.append(f"{qid}: {s!r} should be absent but is in {hits[:4]}")
        for s, allowed in (q.get("only_in") or {}).items():
            hits = sorted(d for d, t in texts.items() if norm(s) in t)
            if not hits or set(hits) - set(allowed):
                problems.append(f"{qid}: {s!r} found in {hits}, expected only in {allowed}")
        tiers = {(docs.get(d) or {}).get("access_tier") for d in src}
        if "restricted" in tiers and q.get("tier") != "restricted":
            problems.append(f"{qid}: a source is restricted but tier is {q.get('tier')}")
    return problems


def overlap(qs: list[dict], others: list[dict], threshold: float = 0.55) -> list[tuple]:
    out = []
    for q in qs:
        w = words(q["question"])
        best = max(((len(w & words(o["question"])) / max(1, len(w | words(o["question"]))), o["id"]) for o in others),
                   default=(0, None))
        if best[0] >= threshold:
            out.append((q["id"], best[1], round(best[0], 2)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", default=str(settings.holdout120_path))
    ap.add_argument("--against-existing", action="store_true")
    a = ap.parse_args()
    qs = [json.loads(l) for l in Path(a.path).open(encoding="utf-8")]
    ids = [q["id"] for q in qs]
    docs, texts = load_texts()
    problems = check(qs, docs, texts)
    if len(set(ids)) != len(ids):
        problems.append("duplicate ids")
    from collections import Counter
    print(f"{len(qs)} questions in {a.path}: " + ", ".join(f"{c} {n}" for c, n in sorted(Counter(q['category'] for q in qs).items())))
    print(f"evidence strings checked: {sum(len(q.get('evidence') or []) for q in qs)}")
    if a.against_existing:
        others = [json.loads(l) for p in (settings.qa_path, settings.answer_holdout_path) for l in Path(p).open(encoding="utf-8")]
        ov = overlap(qs, others)
        print(f"questions with word overlap >= 0.55 against the 158 existing questions: {len(ov)}")
        for x in ov:
            print("  ", x)
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for p in problems:
            print("  " + p)
        sys.exit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
