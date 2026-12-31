"""Evaluate the phase 4 agent on the 128 test questions (plus a held-out routing set).

    python3 scripts/eval_agent.py                 # everything below, saved to data/eval_agent.json
    python3 scripts/eval_agent.py --routing-only  # just the router (fast, no index needed)
    python3 scripts/eval_agent.py --set holdout120   # the 120 held-out questions (saved to data/eval_agent-holdout120.json)

With --set holdout120 the same five checks run on the new questions: routing by category (tenant_document
and permission need documents), retrieval through the agent as each question's user (as_tenant/as_role),
graph answers against each supersession question's graph_refs, SQL counts against each question's
sql_truth query, and every follow_up question's turns against its turn_expect patterns.

1. Routing accuracy by category: a question is routed right when every required tool is in the
   plan and nothing outside required + optional is. Required/optional per category:
     supersession       graph            (+ documents)
     sql_plus_document  sql + documents  (+ graph)
     everything else    documents        (+ graph for versioning, drafts, cross-document, follow-up)
   tests/data/routing_holdout.jsonl has 30 more questions written for phase 4 and not in the test set.
2. Document retrieval through the agent (system principal, like the phase 2/3 eval): the chunks
   of the attempt the agent chose, scored with app/evaluation.py, next to phase 3's run
   (data/eval_hybrid.json); plus how often the corrective loop retried and changed the result.
3. Graph supersession questions: the circulars the graph says were repealed, against the
   reference numbers in the expected answer.
4. SQL questions as tenant users: penalty + open alerts (as the named bank, and as another bank,
   which must be refused), flagged digital-loan credits and overdue high-risk KYC, against a
   direct query on the database.
5. The follow-up conversation (Q127, three turns).
"""
from __future__ import annotations
import argparse, json, re, sys, time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402
from app.evaluation import load_questions, score_run  # noqa: E402

QA = settings.docs_dir.parent / "eval" / "qa_testset.jsonl"
HOLDOUT = Path(__file__).resolve().parent.parent / "tests" / "data" / "routing_holdout.jsonl"
from app.evaluation import ROUTE_REQ as REQ, ROUTE_OPT as OPT  # noqa: E402,F401  (kept here for old imports)


def expected_routes(q):
    from app.evaluation import expected_routes as er
    return er(q["category"])


def routing(qs, holdout):
    from app.agent import router
    by = defaultdict(lambda: [0, 0])
    misses = []
    for q in qs:
        p = router.route(q["question"])
        req, opt = expected_routes(q)
        ok = req <= set(p.routes) <= req | opt
        by[q["category"]][0] += ok; by[q["category"]][1] += 1
        if not ok:
            misses.append((q["id"], p.routes))
    h_ok, h_miss = 0, []
    for r in holdout:
        p = router.route(r["question"])
        req, opt = set(r["required"]), set(r["optional"])
        ok = req <= set(p.routes) <= req | opt
        h_ok += ok
        if not ok:
            h_miss.append((r["id"], p.routes))
    return {"by_category": {k: {"ok": v[0], "n": v[1]} for k, v in by.items()},
            "total": sum(v[0] for v in by.values()), "n": len(qs), "misses": misses,
            "holdout": {"ok": h_ok, "n": len(holdout), "misses": h_miss}, "router": router.settings.router}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--routing-only", action="store_true")
    ap.add_argument("--set", choices=["test", "holdout120"], default="test")
    ap.add_argument("--no-save-run", action="store_true", help="don't save this run for the dashboard's Evaluation tab")
    a = ap.parse_args()
    qs = load_questions(QA if a.set == "test" else settings.holdout120_path)
    holdout = [json.loads(l) for l in HOLDOUT.open(encoding="utf-8")]
    out = {"routing": routing(qs, holdout)}
    r = out["routing"]
    print(f"Routing: {r['total']}/{r['n']} on {'the test set' if a.set == 'test' else a.set}, "
          f"{r['holdout']['ok']}/{r['holdout']['n']} on the phase 4 routing hold-out")
    for m in r["misses"][:12]:
        print(f"  miss {m}")
    for c, v in sorted(r["by_category"].items()):
        print(f"  {c:20s} {v['ok']:3d}/{v['n']}")
    if a.routing_only:
        _save_run(a, out)
        return

    from app.agent import supervisor, kg
    from app.ingestion.catalog import load_catalog
    from app.retrieval import ids
    from app.security.directory import directory
    from app.security.principal import Principal

    # 2. retrieval through the agent
    recs, retries, changed, lat = [], 0, 0, []
    routes = Counter()
    guard = Counter()      # phase 5: output guard action per answer, input blocks
    unsupported = []
    d = directory()

    def P(t, role="COMPLIANCE_OFFICER"):
        u = next(u for u in sorted(d.users.values(), key=lambda u: u.user_id) if u.tenant_id == t and u.role == role and u.is_active)
        return Principal.for_user(u)

    def q_pr(q):
        if q.get("as_tenant"):
            return P(d.tenant_by_code(q["as_tenant"]) or q["as_tenant"], q.get("as_role") or "COMPLIANCE_OFFICER")
        return None

    for q in qs:
        t0 = time.perf_counter()
        text = q["question"]
        if q["category"] == "follow_up" and "Turn 1:" in text:
            text = re.split(r"Turn \d+:\s*", text)[1].strip()
        res = supervisor.run(text, q_pr(q), audit_log=False, use_cache=False)
        g = res.get("guardrails") or {}
        guard["input_blocked" if res.get("blocked") else "input_allowed"] += 1
        guard["output_" + ((g.get("output") or {}).get("action") or "none")] += 1
        if (g.get("output") or {}).get("unsupported"):
            unsupported.append((q["id"], g["output"]["action"], g["output"]["unsupported"][:2]))
        lat.append((time.perf_counter() - t0) * 1000)
        routes[tuple(res["plan"]["routes"])] += 1
        att = res["crag"]["attempts"]
        retries += max(0, len(att) - 1)
        changed += bool(att) and res["crag"]["chosen"] not in (None, 1)
        ranked = [h["doc_id"] for h in res["retrieved"]]
        chosen = next((x for x in att if x["n"] == res["crag"]["chosen"]), None)
        refused = bool(chosen) and chosen["verdict"] in ("incorrect", "refused")
        recs.append({"id": q["id"], "category": q["category"], "question": q["question"],
                     "expected": q["source_doc_ids"], "ranked": ranked, "refused": refused,
                     "routes": res["plan"]["routes"], "attempts": len(att), "forbidden": q.get("forbidden_doc_ids") or []})
    cat = load_catalog(settings.catalog_path)
    m = score_run(recs, cat, ids.default_index())
    base_p = settings.data_dir / ("eval_hybrid.json" if a.set == "test" else f"eval_hybrid-{a.set}.json")
    base = json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else None
    out["documents"] = {"metrics": m, "retries": retries, "chosen_not_first": changed,
                        "median_ms": sorted(lat)[len(lat) // 2], "routes": {"+".join(k): v for k, v in routes.items()},
                        "phase3": (base or {}).get("metrics")}
    print("\nDocuments through the agent (system principal) vs phase 3 retrieval:")
    keys = ["recall@1", "recall@3", "all@6", "mrr@10", "exact_id_hit", "in_force_first", "refused", "false_refusals"]
    for k in keys:
        if k in m:
            b = (base or {}).get("metrics", {}).get(k)
            print(f"  {k:16s} agent {m[k] if not isinstance(m[k], float) else round(m[k], 3)!s:8s} phase 3 {b if not isinstance(b, float) else round(b, 3)}")
    out["guardrails"] = {"counts": dict(guard), "unsupported": unsupported}
    print(f"  guardrails: {dict(guard)}")
    for u in unsupported[:10]:
        print(f"    {u}")
    print(f"  CRAG retries {retries} over {len(qs)} questions; chosen attempt was a rewrite {changed} times; "
          f"median {out['documents']['median_ms']:.0f} ms")

    # 3. graph supersession
    g_ok, g_n, g_miss = 0, 0, []
    for q in qs:
        if q["category"] != "supersession":
            continue
        g_n += 1
        res = kg.answer(q["question"], Principal.system_principal())
        if q.get("graph_refs"):   # held-out sets: the graph's facts must name every expected document
            exp_refs = set(q["graph_refs"])
            text = " ".join(res.facts) + " " + json.dumps(res.detail, default=str)
            got = {r for r in exp_refs if r in text}
            ok = got == exp_refs
        else:
            exp_refs = set(re.findall(r"RBI/\d{4}-\d{2}/SYN-\d+", q["expected_answer"].split("plus")[0]))
            got = set(x for v in (res.detail.get("supersedes") or {}).values() for x in v)
            ok = got == exp_refs
        g_ok += ok
        if not ok:
            g_miss.append((q["id"], sorted(exp_refs), sorted(got)))
    out["graph_supersession"] = {"ok": g_ok, "n": g_n, "misses": g_miss, "backend": kg.stats()}
    what = "exact match of the repealed reference numbers" if a.set == "test" else "graph facts name the expected documents"
    print(f"\nGraph supersession: {g_ok}/{g_n} {what} ({kg.stats()['backend']})")
    for m in g_miss[:8]:
        print(f"  miss {m}")

    # 4. SQL as tenant users
    import sqlite3
    raw = sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True)  # ground truth, direct
    sql_rows = []
    for q in qs:
        if q["category"] != "sql_plus_document":
            continue
        if q.get("sql_truth"):   # held-out sets: the question carries its own ground-truth query
            tid = d.tenant_by_code(q["as_tenant"]) or q["as_tenant"]
            truth = raw.execute(q["sql_truth"]["sql"], (int(tid),)).fetchone()[0]
            res = supervisor.run(q["question"], P(tid, q.get("as_role") or "COMPLIANCE_OFFICER"), audit_log=False)
            facts = " ".join((res["sql"] or {}).get("facts", []))
            got = re.search(q["sql_truth"]["fact"], facts)
            g = int(got.group(1).replace(",", "")) if got else None
            sql_rows.append({"id": q["id"], "as": q["as_tenant"], "truth": truth, "got": g, "ok": g == truth,
                             "routes": res["plan"]["routes"], "template": (res["sql"] or {}).get("template"),
                             "backend": (res["sql"] or {}).get("backend")})
            continue
        if "penalised" in q["question"]:
            code = re.search(r"WHERE t\.code = '(\w+)'", q["expected_answer"]).group(1)
            tid = d.tenant_by_code(code)
            truth = raw.execute("SELECT count(*) FROM fraud_alerts WHERE tenant_id = ? AND status IN ('open','under_review')",
                                (int(tid),)).fetchone()[0]
            res = supervisor.run(q["question"], P(tid), audit_log=False)
            got = re.search(r"has (\d+) open fraud alerts", " ".join((res["sql"] or {}).get("facts", [])))
            other = str(1 if tid != "1" else 2)
            res2 = supervisor.run(q["question"], P(other), audit_log=False)
            sql_rows.append({"id": q["id"], "as": code, "truth": truth, "got": int(got.group(1)) if got else None,
                             "ok": bool(got) and int(got.group(1)) == truth,
                             "other_tenant_refused": (res2["sql"] or {}).get("refused") == "other_tenant",
                             "backend": (res["sql"] or {}).get("backend")})
        else:
            for tid in sorted(d.tenants):
                res = supervisor.run(q["question"], P(tid), audit_log=False)
                facts = " ".join((res["sql"] or {}).get("facts", []))
                if "digital" in q["question"]:
                    truth = raw.execute("SELECT count(*) FROM v_digital_loan_large_credits WHERE tenant_id = ? AND flag_rule_in_force",
                                        (int(tid),)).fetchone()[0]
                    got = re.search(r"has ([\d,]+) such credits", facts)
                else:
                    truth = raw.execute("SELECT count(*) FROM v_kyc_overdue WHERE tenant_id = ? AND risk_category = 'high'",
                                        (int(tid),)).fetchone()[0]
                    got = re.search(r"has ([\d,]+) active high-risk customers overdue", facts)
                g = int(got.group(1).replace(",", "")) if got else None
                sql_rows.append({"id": q["id"], "as": d.tenants[tid]["code"], "truth": truth, "got": g, "ok": g == truth,
                                 "backend": (res["sql"] or {}).get("backend")})
    out["sql"] = sql_rows
    print(f"\nSQL: {sum(r['ok'] for r in sql_rows)}/{len(sql_rows)} counts match a direct query; "
          f"other bank refused on {sum(r.get('other_tenant_refused', False) for r in sql_rows)}/"
          f"{sum('other_tenant_refused' in r for r in sql_rows)} penalty questions "
          f"(backend {sql_rows[0]['backend'] if sql_rows else '-'})")
    for r in sql_rows:
        if not r["ok"]:
            print(f"  miss {r}")

    # 5. follow-up conversations
    convs = []
    if a.set == "test":
        convs.append(("Q127", P("1"), ["What is the cooling-off period for digital loans up to one year?", "And for longer loans?",
                                       "Will that change?"], [r"\b1 day", r"\b3 days", r"\b5 days|2027-04-01"]))
    for q in qs:
        if q["category"] == "follow_up" and q.get("turn_expect"):
            turns = [t.strip() for t in re.split(r"Turn \d+:\s*", q["question"]) if t.strip()]
            convs.append((q["id"], q_pr(q) or P("1"), turns, q["turn_expect"]))
    fu = []
    for qid, pr, turns, want in convs:
        conv = f"eval-{qid.lower()}-{int(time.time() * 1000)}"
        for t, w in zip(turns, want):
            res = supervisor.run(t, pr, conversation_id=conv, audit_log=False)
            fu.append({"id": qid, "turn": t, "resolved": res["resolved_question"], "routes": res["plan"]["routes"],
                       "ok": bool(re.search(w, res["answer"], re.I))})
    out["follow_up"] = fu
    print(f"\nFollow-up: {sum(x['ok'] for x in fu)}/{len(fu)} turns answered with the expected value "
          f"({len(convs)} conversation(s))")
    for x in fu:
        print(f"  {x['id']} {x['turn']!r} -> {x['resolved']!r} {x['routes']} {'ok' if x['ok'] else 'MISS'}")
    name = "eval_agent.json" if a.set == "test" else f"eval_agent-{a.set}.json"
    (settings.data_dir / name).write_text(json.dumps({**out, "records": recs}, indent=1, default=str), encoding="utf-8")
    _save_run(a, out)


def _save_run(a, out):
    """A compact run for the dashboard's Evaluation tab (EVAL_RUNS_DIR/routing/)."""
    if a.no_save_run:
        return
    from app.quality import runs as eval_runs
    r = out["routing"]
    run = {"set": "test128" if a.set == "test" else a.set, "routing_only": a.routing_only, "router": r.get("router"),
           "routing": {"ok": r["total"], "n": r["n"], "accuracy": round(r["total"] / r["n"], 4) if r["n"] else None,
                       "by_category": r["by_category"], "misses": r["misses"][:50],
                       "holdout": {k: r["holdout"][k] for k in ("ok", "n")} if a.set == "test" else None}}
    d = out.get("documents")
    if d:
        run["documents"] = {"metrics": {k: v for k, v in d["metrics"].items()}, "crag_retries": d["retries"],
                            "chosen_not_first": d["chosen_not_first"], "median_ms": round(d["median_ms"], 1),
                            "routes": d["routes"]}
    for k in ("graph_supersession",):
        if out.get(k):
            run[k] = {"ok": out[k]["ok"], "n": out[k]["n"]}
    if out.get("sql") is not None:
        run["sql"] = {"ok": sum(x["ok"] for x in out["sql"]), "n": len(out["sql"])}
    if out.get("follow_up") is not None:
        run["follow_up"] = {"ok": sum(x["ok"] for x in out["follow_up"]), "n": len(out["follow_up"])}
    if out.get("guardrails"):
        run["guardrails"] = out["guardrails"]["counts"]
    p = eval_runs.save_kind("routing", run)
    print(f"saved {p}")


if __name__ == "__main__":
    main()
