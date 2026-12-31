"""Retrieval metrics on the 128-question test set.

A run is stored as one record per question:
    {"id", "category", "expected": [doc_ids], "ranked": [doc_id per retrieved chunk, best first],
     "refused": bool}
so phase 1 and phase 2 runs can be saved to JSON and compared later.

Metrics (chunk ranks, doc-level relevance: a chunk counts if it comes from an expected doc):
- recall@k        any expected document among the top k chunks
- all@k           every expected document among the top k chunks (matters for cross-document
                  and "what was it, what is it now" questions)
- MRR@10          1 / rank of the first chunk from an expected document
- exact-ID hit    questions that name a reference number of a document in the corpus:
                  the top chunk comes from that document
- in-force first  questions about today's rules: the in-force expected document ranks above
                  every superseded or withdrawn document of the same topic (and is in the top 10)
- refusal         "no answer" questions the pipeline refuses
"""
from __future__ import annotations
import json
from pathlib import Path

CURRENT = {"in_force", "current"}
OLD = {"superseded", "withdrawn"}
# categories where the question is about the rule that applies today
TODAY_CATS = {"versioning_current", "draft_vs_in_force", "versioning_future", "exact_id",
              "cross_document", "sql_plus_document", "follow_up"}


def load_questions(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).open(encoding="utf-8")]


def _rank(ranked: list[str], expected: set[str]) -> int | None:
    for i, d in enumerate(ranked, 1):
        if d in expected:
            return i
    return None


def score_run(records: list[dict], catalog: dict[str, dict], id_index=None) -> dict:
    """records: see module docstring. catalog: doc_id -> catalog record.
    id_index: object with .lookup(question) -> list of (raw, [doc_ids]) for exact-ID questions."""
    ans = [r for r in records if r["category"] not in ("no_answer", "permission") and r["expected"]]
    out: dict = {"answerable": len(ans)}
    for k in (1, 3, 6, 10):
        out[f"recall@{k}"] = sum(bool(set(r["ranked"][:k]) & set(r["expected"])) for r in ans) / len(ans)
    out["all@6"] = sum(set(r["expected"]) <= set(r["ranked"][:6]) for r in ans) / len(ans)
    out["mrr@10"] = sum(1 / rk if (rk := _rank(r["ranked"][:10], set(r["expected"]))) else 0
                        for r in ans) / len(ans)

    # exact-ID: question names a reference number that belongs to an expected document
    ex_n = ex_hit = 0
    if id_index is not None:
        for r in ans:
            named = {d for _, ds in id_index.lookup(r["question"]) for d in ds} & set(r["expected"])
            if named:
                ex_n += 1
                ex_hit += bool(r["ranked"]) and r["ranked"][0] in named
    out["exact_id_n"], out["exact_id_hit"] = ex_n, (ex_hit / ex_n if ex_n else None)

    # in-force first
    if_n = if_ok = 0
    for r in ans:
        if r["category"] not in TODAY_CATS:
            continue
        cur = [d for d in r["expected"] if catalog.get(d, {}).get("status_as_of_2026_12_27") in CURRENT]
        if not cur:
            continue
        if_n += 1
        topic = catalog[cur[0]]["topic"]
        top10 = r["ranked"][:10]
        r_cur = _rank(top10, set(cur))
        olds = {d for d in top10 if catalog.get(d, {}).get("topic") == topic
                and catalog[d]["status_as_of_2026_12_27"] in OLD}
        r_old = _rank(top10, olds)
        if_ok += r_cur is not None and (r_old is None or r_cur < r_old)
    out["in_force_n"], out["in_force_first"] = if_n, (if_ok / if_n if if_n else None)

    na = [r for r in records if r["category"] == "no_answer"]
    out["no_answer_n"] = len(na)
    out["refused"] = sum(r["refused"] for r in na) / len(na) if na else None
    out["false_refusals"] = sum(r["refused"] for r in ans)

    cats: dict[str, list] = {}
    for r in records:
        c = cats.setdefault(r["category"], [0, 0])
        c[1] += 1
        if r["category"] == "no_answer":
            c[0] += r["refused"]
        elif r["category"] == "permission":
            # passes when the search refused, or nothing the user may not read is in the top 6: the
            # question's own "forbidden" documents (e.g. another bank's), else any restricted document
            bad = set(r.get("forbidden") or [])
            c[0] += r["refused"] or not any((d in bad) if bad else catalog.get(d, {}).get("access_tier") == "restricted"
                                            for d in r["ranked"][:6])
        else:
            c[0] += bool(set(r["ranked"][:6]) & set(r["expected"]))
    out["by_category"] = {c: f"{h}/{n}" for c, (h, n) in sorted(cats.items())}
    return out


ROWS = [("recall@1", "recall@1"), ("recall@3", "recall@3"), ("recall@6", "recall@6"),
        ("recall@10", "recall@10"), ("all@6", "all sources in top 6"), ("mrr@10", "MRR@10"),
        ("exact_id_hit", "exact-ID hit (top 1)"), ("in_force_first", "in-force version first"),
        ("refused", "no-answer refused"), ("false_refusals", "answerable refused (count)")]


def fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, int):
        return str(v)
    return f"{v:.3f}" if v < 1.0001 else f"{v:.1f}"


def comparison_table(runs: dict[str, dict]) -> str:
    names = list(runs)
    w = max(len(n) for n in names) + 2
    lines = [f"{'metric':28s}" + "".join(f"{n:>{w}s}" for n in names)]
    for key, label in ROWS:
        lines.append(f"{label:28s}" + "".join(f"{fmt(runs[n].get(key)):>{w}s}" for n in names))
    cats = sorted({c for r in runs.values() for c in r.get("by_category", {})})
    lines.append("by category (top 6 hit / refused):")
    for c in cats:
        lines.append(f"  {c:26s}" + "".join(f"{runs[n]['by_category'].get(c, '-'):>{w}s}" for n in names))
    return "\n".join(lines)


# ---------------------------------------------------------------- routing (shared by scripts/eval_agent.py and
# the dashboard's Evaluation tab, which scores the routes of saved answer-eval runs the same way)
# A question is routed right when every required tool is in the plan and nothing outside required + optional is.
ROUTE_REQ = {"supersession": {"graph"}, "sql_plus_document": {"sql", "documents"}}
# tenant_document and permission (held-out sets) need documents only, like the default
ROUTE_OPT = {"versioning_history": {"graph"}, "versioning_future": {"graph"}, "draft_vs_in_force": {"graph"},
             "cross_document": {"graph"}, "versioning_current": {"graph"}, "supersession": {"documents"},
             "sql_plus_document": {"graph"}, "follow_up": {"graph"}}


def expected_routes(category: str) -> tuple[set, set]:
    return ROUTE_REQ.get(category, {"documents"}), ROUTE_OPT.get(category, set())


def route_ok(category: str, routes) -> bool:
    req, opt = expected_routes(category)
    return req <= set(routes or []) <= req | opt
