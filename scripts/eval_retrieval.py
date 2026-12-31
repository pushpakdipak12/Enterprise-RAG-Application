"""Evaluate retrieval on the 128 test questions and compare with phase 1.

    python scripts/eval_retrieval.py                      # hybrid run, metrics + phase 1 comparison
    python scripts/eval_retrieval.py --modes dense,sparse,hybrid   # ablation on the same index
    python scripts/eval_retrieval.py --show 12            # also print the hits of 12 mixed questions
    python scripts/eval_retrieval.py --category exact_id --show 5 --answer
    python scripts/eval_retrieval.py --save-baseline      # store this run as data/eval_phase1.json
    python scripts/eval_retrieval.py --as 1:COMPLIANCE_OFFICER   # as a tenant user (phase 3 filters)
    python scripts/eval_retrieval.py --version current    # strict: never superseded, even for history questions
    python scripts/eval_retrieval.py --set holdout120     # the 120 held-out questions (tests/data/holdout120.jsonl)

Metrics are explained in app/evaluation.py. The phase 1 column comes from data/eval_phase1.json
(dense-only retrieval on the phase 1 index, saved before phase 2 was built) and the phase 2 column
from data/eval_phase2.json (phase 2 hybrid retrieval, saved before phase 3 was built).
Without --as, questions run as the system principal (shared corpus, every topic), like phase 2; a question
with "as_tenant" (and "as_role", default COMPLIANCE_OFFICER) runs as that bank's user, so private-document
and permission questions are tested with the right filters.
Each run is written to data/eval_<mode>.json with every question's ranking (data/eval_<mode>-<set>.json for
the held-out sets; the phase 1 and phase 2 columns exist only for the 128-question test set).
"""
from __future__ import annotations
import argparse, json, re, sys, time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402
from app.evaluation import load_questions, score_run, comparison_table  # noqa: E402
from app.ingestion.catalog import load_catalog  # noqa: E402
from app.retrieval import retriever, ids  # noqa: E402
from app import rag, store  # noqa: E402
from app.security.directory import directory  # noqa: E402
from app.security.principal import Principal  # noqa: E402

QA = settings.docs_dir.parent / "eval" / "qa_testset.jsonl"


def pick(qs, n, category):
    if category:
        return [q for q in qs if q["category"] == category][:n]
    by_cat = defaultdict(list)
    for q in qs:
        by_cat[q["category"]].append(q)
    out = []
    while len(out) < n and any(by_cat.values()):
        for cat in list(by_cat):
            if by_cat[cat] and len(out) < n:
                out.append(by_cat[cat].pop(0))
    return out


PR = None      # principal for every question (--as)
VERSION = None  # version for every question (--version)


def principal_for(spec: str | None) -> Principal | None:
    if not spec:
        return None
    t, role = spec.split(":")
    u = next(u for u in sorted(directory().users.values(), key=lambda u: u.user_id)
             if u.tenant_id == t and u.role == role and u.is_active)
    return Principal.for_user(u)


def q_principal(q):
    """--as for every question, else the question's own as_tenant/as_role, else the system principal (None)."""
    if PR is not None or not q.get("as_tenant"):
        return PR
    d = directory()
    t = d.tenant_by_code(q["as_tenant"]) or q["as_tenant"]
    return principal_for(f"{t}:{q.get('as_role') or 'COMPLIANCE_OFFICER'}")


def run(qs, mode, depth=20):
    recs, t0 = [], time.perf_counter()
    for q in qs:
        text = q["question"]
        if q["category"] == "follow_up":   # retrieval sees the first turn (later turns need the conversation)
            text = re.split(r"Turn \d+:\s*", text)[1].strip() if "Turn 1:" in text else text
        r = retriever.retrieve(text, depth, mode=mode, principal=q_principal(q), version=VERSION)
        recs.append({"id": q["id"], "category": q["category"], "question": q["question"],
                     "expected": q["source_doc_ids"] if q["category"] != "no_answer" else [],
                     "ranked": [h.doc_id for h in r.hits], "refused": r.refused, "reason": r.reason,
                     "version": r.version.mode, "forbidden": q.get("forbidden_doc_ids") or [], "tenants": sorted({h.payload["tenant_id"] for h in r.hits})})
    return recs, (time.perf_counter() - t0) * 1000 / max(len(qs), 1)


def show(q, mode, k, answer):
    r = retriever.retrieve(q["question"], k, mode=mode, principal=PR, version=VERSION)
    exp = q.get("source_doc_ids") or []
    print(f"\n{q['id']} [{q['category']}]  refused={r.refused} ({r.reason})")
    print(f"  Q: {q['question']}")
    print(f"  expected: {', '.join(exp) or '(no answer)'}   |  {q['expected_answer'][:140]}")
    if r.known_ids or r.unknown_ids:
        print(f"  ids: known={r.known_ids} unknown={r.unknown_ids}")
    for h in r.hits:
        star = "*" if h.doc_id in exp else " "
        p, s = h.payload, h.scores
        print(f"   {star} {h.score:.3f} {h.doc_id} p{p['page']} para {p.get('paragraph') or '-'} [{p['status']}]"
              f" dense={s.get('dense', '-')} bm25={s.get('sparse', '-')} rerank={s.get('rerank', '-')}"
              f" prior={s.get('prior', '-')}{' TABLE' if p.get('has_table') else ''}  {p['title'][:50]}")
    if answer:
        a = rag.answer(q["question"], k, principal=PR, version=VERSION, audit_log=False)
        print(f"  A ({a['generator']['backend']}, trace {a['trace_id']}): {a['answer'][:400]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default=settings.retrieval_mode, help="comma list of dense,sparse,hybrid")
    ap.add_argument("--k", type=int, default=settings.top_k, help="top k for --show")
    ap.add_argument("--show", type=int, default=0, help="print the hits of N questions")
    ap.add_argument("--category")
    ap.add_argument("--answer", action="store_true", help="with --show, also run the answer pipeline")
    ap.add_argument("--save-baseline", action="store_true")
    ap.add_argument("--no-save-run", action="store_true", help="don't save this run for the dashboard's Evaluation tab")
    ap.add_argument("--as", dest="as_", help="TENANT:ROLE, e.g. 1:COMPLIANCE_OFFICER")
    ap.add_argument("--version", choices=["auto", "current", "all"])
    ap.add_argument("--set", choices=["test", "holdout", "holdout120"], default="test",
                    help="test = the 128 questions; holdout = 30 (phase 6); holdout120 = 120 (2026-12-28)")
    a = ap.parse_args()
    global PR, VERSION
    PR = principal_for(a.as_)
    VERSION = None if a.version in (None, "auto") else a.version

    qs = load_questions({"test": QA, "holdout": settings.answer_holdout_path,
                         "holdout120": settings.holdout120_path}[a.set])
    catalog = load_catalog(settings.catalog_path)
    idx = ids.default_index()
    modes = [m.strip() for m in a.modes.split(",") if m.strip()]

    if a.show:
        for q in pick(qs, a.show, a.category):
            show(q, modes[-1], a.k, a.answer)

    sel = [q for q in qs if q["category"] == a.category] if a.category else qs
    runs, info = {}, {}
    base = settings.data_dir / "eval_phase1.json"
    if base.exists() and not a.category and a.set == "test":
        runs["phase1"] = score_run(json.loads(base.read_text(encoding="utf-8"))["records"], catalog, idx)
    base2 = settings.data_dir / "eval_phase2.json"
    if base2.exists() and not a.category and a.set == "test":
        runs["phase2"] = score_run(json.loads(base2.read_text(encoding="utf-8"))["records"], catalog, idx)
    tag = "p3" + (f"-{a.as_.split(':')[1].lower()}" if a.as_ else "") + (f"-{VERSION}" if VERSION else "")
    for m in modes:
        recs, ms = run(sel, m)
        runs[f"{tag}-{m}"] = score_run(recs, catalog, idx)
        info[m] = ms
        suffix = tag[2:].replace(":", "_") + ("" if a.set == "test" else f"-{a.set}")
        out = settings.data_dir / ("eval_phase1.json" if a.save_baseline else f"eval_{m}{suffix}.json")
        out.write_text(json.dumps({"name": f"{tag}-{m}", "records": recs, "metrics": runs[f"{tag}-{m}"]}, indent=1), encoding="utf-8")
        leaks = []
        for q, r in zip(sel, recs):
            pq = q_principal(q)
            if pq is not None and set(r["tenants"]) - {settings.shared_tenant_id, pq.tenant_id}:
                leaks.append(r["id"])
        if PR or any(q.get("as_tenant") for q in sel):
            print(f"{tag}-{m}: questions with another tenant's chunk in the results: {len(leaks)}")

    rr = retriever.reranker_info()
    who = f"{PR.role} of tenant {PR.tenant_id}" if PR else "system principal"
    if not PR and any(q.get("as_tenant") for q in sel):
        who += f" ({sum(bool(q.get('as_tenant')) for q in sel)} questions as their bank's user)"
    # the Evaluation tab reads these: one compact run per mode (whole set only, not a --category slice)
    if not a.category and not a.no_save_run:
        from app.quality import runs as eval_runs
        set_name = {"test": "test128", "holdout": "holdout30", "holdout120": "holdout120"}[a.set]
        for m in modes:
            p = eval_runs.save_kind("retrieval", {
                "set": set_name, "mode": m, "questions": len(sel), "principal": who, "version": a.version or "auto",
                "embedder": retriever.index_info()["embed_backend"], "reranker": rr["backend"],
                "reranker_model": rr["model"], "ms_per_question": round(info[m], 1),
                "metrics": runs[f"{tag}-{m}"]})
            print(f"saved {p}")
    print(f"\n=== {a.set}: {who}, version {a.version or 'auto'} | retrieval on {len(sel)} questions | embedder {retriever.index_info()['embed_backend']} | "
          f"reranker {rr['backend']} ({rr['model']}) | ms/question "
          + ", ".join(f"{m} {v:.0f}" for m, v in info.items()) + " ===")
    print(comparison_table(runs))
    store.close()


if __name__ == "__main__":
    main()
