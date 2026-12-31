"""Answer evaluation, RAGAS-style: faithfulness, answer relevance, context precision and recall,
and answer correctness against the expected answers.

    python scripts/eval_answers.py                      # test128 + holdout30, the agent (/api/chat), judge auto
    python scripts/eval_answers.py --set holdout120     # the 120 held-out questions written on 2026-12-28
    python scripts/eval_answers.py --set holdout --endpoint ask   # the phase 3 pipeline (/api/ask) instead
    python scripts/eval_answers.py --judge offline      # force the offline scorer
    python scripts/eval_answers.py --max-drop 0.03 --floor faithfulness=0.8   # CI gate (exit 1 on failure)

Live runs (real model answers, e.g. Groq GPT-OSS)
    python scripts/eval_answers.py --set holdout120 --live --pause 20 --judge offline
    python scripts/eval_answers.py --set holdout120 --live --resume      # carry on after a daily limit
    python scripts/eval_answers.py --rejudge data/eval_runs/answers-holdout120-live-....json --judge ragas

  --live makes the run about the model, not the fallback:
  - it stops at once when no LLM is configured;
  - it keeps the agent's other LLM calls off unless --full-agent: ROUTER=rules and CRAG_GRADER=lexical
    (the rules route 158/158 test questions right), so each question costs about one model call;
  - the router waits for Groq's per-minute limit (RETRY_MAX_S=60, LLM_RETRIES=3), breakers are reset
    before each question, and a question whose answer fell back to the extractive answerer is asked
    again after the wait the provider names (up to --max-attempts times);
  - a daily limit (Groq "tokens/requests per day") stops the run; finished questions are kept in
    data/eval_runs/progress-<set>-<endpoint>.jsonl and --resume carries on from there;
  - every row says which model wrote the answer (answered_by), and the headline generation metrics are
    computed only on answers written by a live LLM. Fallback answers are reported separately, and the run
    is marked NOT VALID FOR MODEL METRICS (exit code 2) when more than --max-fallback of them fell back.
  Without --live the old behaviour is kept (CI and offline runs), but the fallback share is still reported.

Question sets
    test        the 128-question test set (<DOCS_DIR>/../eval/qa_testset.jsonl). Retrieval and routing were
                tuned on it in phases 2-5, so its scores are optimistic.
    holdout     30 questions written for phase 6 (tests/data/answer_holdout.jsonl), not used for tuning.
    holdout120  120 questions written on 2026-12-28 from the PDF text (tests/data/holdout120.jsonl), not used
                for tuning; scripts/check_eval_set.py checks every expected answer against the PDFs.
    both        test + holdout (as before);  all  test + holdout + holdout120

Judges (EVAL_JUDGE or --judge)
    ragas    the ragas library with an LLM judge (Gemini or Groq, EVAL_JUDGE_PROVIDER), see app/quality/ragas_judge.py
    offline  app/quality/scorer.py: figures + content words, no model. Always runs; also saved next to
             the judge's scores when the judge runs.
    auto     ragas when it can run, else offline. The run says which judge ran.
  --rejudge FILE scores the answers of a saved run again (e.g. answers written by Groq today, judged by
  Gemini tomorrow), so generation and judging don't share one provider's daily quota.

Who asks: the system principal (shared corpus, full clearance), like the retrieval eval; a question with
"as_tenant" / "as_role" asks as that bank's user (default role COMPLIANCE_OFFICER); the 128-set SQL
questions as the named bank's compliance officer, the permission question as a Tarangini BRANCH_OPS user,
follow-up questions as turns of one conversation. The cache is off for the run. The cost ledger and the
live samples are not written (COST_TRACKING=false, ONLINE_EVAL_SAMPLE_RATE=0 here).

Each run is saved to EVAL_RUNS_DIR (default data/eval_runs/) and compared with the previous run of
the same set and judge; the comparison fails (exit code 1) when a metric fell by more than
--max-drop, or is under a --floor.
"""
from __future__ import annotations
import os, sys
import argparse, json, re, time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LLM_PROVIDERS = ("groq", "gemini")


def parse_args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["test", "holdout", "holdout120", "both", "all"], default="both")
    ap.add_argument("--endpoint", choices=["agent", "ask"], default="agent")
    ap.add_argument("--judge", choices=["auto", "ragas", "offline"], default=None)
    ap.add_argument("--judge-metrics", default="", help="comma list, e.g. faithfulness,answer_correctness (fewer judge calls)")
    ap.add_argument("--judge-pause", type=float, default=None, help="seconds between judged questions (ragas)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="", help="comma-separated question ids")
    ap.add_argument("--category", default="", help="only this category")
    ap.add_argument("--baseline", default="", help="compare with this run file instead of the previous run")
    ap.add_argument("--max-drop", type=float, default=0.03)
    ap.add_argument("--floor", action="append", default=[], help="metric=value, e.g. faithfulness=0.8 (repeatable)")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--live", action="store_true", help="require real model answers (see the module docstring)")
    ap.add_argument("--full-agent", action="store_true", help="with --live: keep the LLM router and LLM grader on")
    ap.add_argument("--pause", type=float, default=None, help="seconds between questions (live default 20)")
    ap.add_argument("--max-attempts", type=int, default=4, help="with --live: asks per question on a rate limit")
    ap.add_argument("--max-fallback", type=float, default=0.10,
                    help="largest share of fallback answers for a run to count as a model run")
    ap.add_argument("--resume", action="store_true", help="skip questions already in the progress file")
    ap.add_argument("--rejudge", default="", help="score the answers saved in this run file again")
    return ap.parse_args(argv)


A = parse_args() if __name__ == "__main__" else None
if A is not None and A.live:
    # before app.config is imported: these settings are read once
    if not A.full_agent:
        os.environ.setdefault("ROUTER", "rules")
        os.environ.setdefault("CRAG_GRADER", "lexical")
    os.environ.setdefault("RETRY_MAX_S", "60")
    os.environ.setdefault("LLM_RETRIES", "3")
    os.environ.setdefault("BREAKER_FAILURES", "50")
os.environ.setdefault("COST_TRACKING", "false")
os.environ.setdefault("CACHE", "false")
os.environ.setdefault("ONLINE_EVAL_SAMPLE_RATE", "0")   # eval answers are not live samples

from app.config import settings  # noqa: E402
from app.evaluation import load_questions  # noqa: E402
from app.quality import runs, scorer  # noqa: E402


def principal_for(q: dict):
    from app.security.directory import directory
    from app.security.principal import Principal
    d = directory()

    def P(t, role="COMPLIANCE_OFFICER"):
        u = next(u for u in sorted(d.users.values(), key=lambda u: u.user_id)
                 if u.tenant_id == t and u.role == role and u.is_active)
        return Principal.for_user(u)
    if q.get("as_tenant"):
        return P(d.tenant_by_code(q["as_tenant"]) or q["as_tenant"], q.get("as_role") or "COMPLIANCE_OFFICER")
    if q["category"] == "sql_plus_document":
        m = re.search(r"WHERE t\.code = '(\w+)'", q.get("expected_answer", ""))
        return P(d.tenant_by_code(m.group(1)) if m else "1")
    if q["category"] == "permission":
        return P("1", "BRANCH_OPS")
    if q["category"] == "follow_up":
        return P("1")
    return Principal.system_principal()


def answered_by(res: dict) -> str:
    """Who wrote the final answer: "groq/<model>", "gemini/<model>", "extractive", "composed" (rules joined
    the tools' results without a model), "none" (refusal, no answer generated)."""
    models = res.get("models") or {}
    syn = models.get("synthesis")
    if syn and syn.get("provider"):
        return f"{syn['provider']}/{syn.get('model') or ''}".rstrip("/")
    gen = res.get("generator") or {}
    backend = gen.get("backend") or "none"
    routes = (res.get("plan") or {}).get("routes")
    if routes and routes != ["documents"]:
        return "composed" + (f"+{backend}" if backend not in ("none", "") else "")
    return f"{backend}/{gen['model']}" if gen.get("model") and backend in LLM_PROVIDERS else backend


def is_live(who: str, res: dict) -> bool:
    if who.split("/")[0] not in LLM_PROVIDERS:
        return False
    return not any("every model failed" in d for d in res.get("degraded") or [])


def ask(q: dict, endpoint: str) -> dict:
    from app import rag
    from app.agent import supervisor
    pr = principal_for(q)
    t0 = time.perf_counter()
    if q["category"] == "follow_up":
        turns = [t.strip() for t in re.split(r"Turn \d+:\s*", q["question"]) if t.strip()]
        conv, outs = f"eval-{q['id']}-{int(time.time() * 1000)}", []
        for t in turns:
            outs.append(supervisor.run(t, pr, conversation_id=conv, audit_log=False, use_cache=False, include_context=True))
        res = dict(outs[-1])
        res["answer"] = "\n".join(o["answer"] for o in outs)
        res["turn_answers"] = [o["answer"] for o in outs]
        res["knows"] = any(o["knows"] for o in outs)
        res["context"] = [c for o in outs for c in o.get("context") or []]
        res["context_doc_ids"] = [c for o in outs for c in o.get("context_doc_ids") or []]
        res["degraded"] = [x for o in outs for x in o.get("degraded") or []]
        res["cost"] = {"cost_usd": sum((o.get("cost") or {}).get("cost_usd", 0) for o in outs),
                       "llm_calls": sum((o.get("cost") or {}).get("llm_calls", 0) for o in outs)}
        whos = [answered_by(o) for o in outs]
        res["_answered_by"] = whos[-1] if len(set(whos)) == 1 else "+".join(whos)
        lives = [is_live(w, o) for w, o in zip(whos, outs)]
        res["_live"] = any(lives) and all(lv or w == "none" for lv, w in zip(lives, whos))
    else:
        if endpoint == "ask":
            res = rag.answer(q["question"], principal=pr, audit_log=False, use_cache=False, include_context=True)
        else:
            res = supervisor.run(q["question"], pr, audit_log=False, use_cache=False, include_context=True)
        res["_answered_by"] = answered_by(res)
        res["_live"] = is_live(res["_answered_by"], res)
    res["_latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    res["_as"] = f"{pr.tenant_id}:{pr.role}"
    return res


def summarize_calls(calls: list[dict]) -> dict:
    out = {"n": len(calls), "ok": sum(c["ok"] for c in calls), "by_purpose": {}, "errors": [],
           "rate_limited": sum(bool(c.get("rate_limit")) for c in calls)}
    for c in calls:
        k = f"{c['purpose']}:{c['provider']}"
        b = out["by_purpose"].setdefault(k, [0, 0])
        b[0] += c["ok"]; b[1] += 1
        if not c["ok"]:
            out["errors"].append((c["purpose"], c["provider"], (c.get("error") or "")[:160],
                                  (c.get("rate_limit") or {}).get("kind")))
    out["errors"] = out["errors"][:6]
    return out


def needs_model(q: dict, res: dict) -> bool:
    """The question should get a model-written answer: not a refusal question, and the pipeline found
    something to answer from (a refusal before generation needs no model)."""
    if q["category"] in scorer.REFUSAL_CATEGORIES:
        return False
    return (res.get("_answered_by") or "none") != "none"


class DailyLimit(Exception):
    def __init__(self, wait_s, msg):
        super().__init__(msg)
        self.wait_s, self.msg = wait_s, msg


def ask_live(q: dict, endpoint: str, max_attempts: int) -> tuple[dict, list, int]:
    from app import resilience
    from app.llm import router
    attempts, all_calls = 0, []
    while True:
        attempts += 1
        for p in LLM_PROVIDERS:   # an open breaker from an earlier question would skip the model at once
            resilience.reset(p)
        with router.recording() as calls:
            res = ask(q, endpoint)
        all_calls += calls
        if res["_live"] or not needs_model(q, res):
            return res, all_calls, attempts
        rls = [c["rate_limit"] for c in calls if c.get("rate_limit")]
        day = [r for r in rls if r["kind"] == "day"]
        if day:
            raise DailyLimit(max((r["wait_s"] or 0) for r in day) or None, day[0]["message"])
        if attempts >= max_attempts:
            return res, all_calls, attempts
        waits = [r["wait_s"] for r in rls if r.get("wait_s")]
        wait = min(max(waits) + 2, 120) if waits else (60 if rls else 10)
        why = "rate limit (per minute)" if rls else "model call failed: " + "; ".join(
            (c.get("error") or "")[:80] for c in calls if not c["ok"])[:200]
        print(f"    {q['id']}: answer fell back ({res['_answered_by']}); {why}; waiting {wait:.0f}s, "
              f"attempt {attempts + 1}/{max_attempts}", flush=True)
        time.sleep(wait)


def make_row(q: dict, res: dict, calls: list | None, attempts: int) -> dict:
    ctx = list(res.get("context") or [])
    expects_refusal = q["category"] in scorer.REFUSAL_CATEGORIES
    sc = scorer.score(q["question"], res["answer"], res["knows"], ctx, q.get("expected_answer"),
                      q.get("source_doc_ids") or [], res.get("context_doc_ids") or [], expects_refusal)
    gen = (res.get("generator") or {}).get("backend") or ((res.get("models") or {}).get("documents") or {}).get("provider")
    guard = ((res.get("guardrails") or {}).get("output") or {}).get("action")
    return {"id": q["id"], "category": q["category"], "tier": q.get("tier"), "as": res["_as"],
            "question": q["question"], "expected": q.get("expected_answer"), "answer": res["answer"],
            "turn_answers": res.get("turn_answers"),
            "knows": res["knows"], "routes": (res.get("plan") or {}).get("routes"), "generator": gen,
            "answered_by": res["_answered_by"], "live_llm": bool(res["_live"]), "guard": guard,
            "degraded": res.get("degraded") or [], "attempts": attempts,
            "llm_calls_seen": summarize_calls(calls) if calls is not None else None,
            "context_doc_ids": res.get("context_doc_ids") or [], "context_chunks": len(ctx),
            "contexts": ctx, "expected_docs": q.get("source_doc_ids") or [],
            "latency_ms": res["_latency_ms"], "cost_usd": (res.get("cost") or {}).get("cost_usd", 0),
            "llm_calls": (res.get("cost") or {}).get("llm_calls", 0), "scores": sc, "scores_offline": sc}


def progress_path(name: str, endpoint: str) -> Path:
    return settings.eval_runs_dir / f"progress-{name}-{endpoint}.jsonl"


def answer_all(name: str, qs: list[dict], endpoint: str, live: bool, pause: float, max_attempts: int,
               resume: bool, save_progress: bool) -> tuple[list[dict], bool]:
    """Ask every question. Returns (rows, finished); finished is False when a daily limit stopped the run."""
    rows, done = [], {}
    pp = progress_path(name, endpoint)
    if resume and pp.exists():
        for line in pp.open(encoding="utf-8"):
            r = json.loads(line)
            done[r["id"]] = r
        print(f"  resuming: {len(done)} of {len(qs)} questions already answered ({pp.name})")
    elif save_progress and pp.exists():
        pp.unlink()
    if save_progress:
        pp.parent.mkdir(parents=True, exist_ok=True)
    for i, q in enumerate(qs, 1):
        if q["id"] in done:
            rows.append(done[q["id"]])
            continue
        t0 = time.time()
        if live:
            try:
                res, calls, attempts = ask_live(q, endpoint, max_attempts)
            except DailyLimit as e:
                wait = f"{e.wait_s / 60:.0f} min" if e.wait_s else "a while"
                print("\n" + "!" * 78)
                print(f"  DAILY LIMIT reached at {q['id']} ({len(rows)} of {len(qs)} answered in this set).")
                print(f"  The provider says: {e.msg[:240]}")
                print("  Nothing was scored with fallback answers. Run the same command with --resume after the")
                print(f"  limit resets (in about {wait}); answered questions are kept in {pp}.")
                print("!" * 78)
                return rows, False
        else:
            from app.llm import router
            with router.recording() as calls:
                res = ask(q, endpoint)
            attempts = 1
        row = make_row(q, res, calls, attempts)
        rows.append(row)
        if save_progress:
            with pp.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        if live:
            print(f"  {i:3d}/{len(qs)} {q['id']:6s} {row['answered_by'][:38]:38s} {time.time() - t0:5.1f}s"
                  + ("" if row["live_llm"] or not needs_model(q, res) else "   <- FALLBACK"), flush=True)
        elif i % 20 == 0:
            print(f"  {name}: {i}/{len(qs)}", flush=True)
        if pause and i < len(qs):
            time.sleep(pause)
    return rows, True


def judge_rows(rows: list[dict], judge: str, metrics: tuple | None, pause: float) -> tuple[str, str | None]:
    """Score the rows with the ragas judge in place; returns (judge used, note)."""
    if judge not in ("ragas", "auto"):
        return "offline", None
    from app.quality import ragas_judge
    ok, why = ragas_judge.available()
    if not ok:
        if judge == "ragas":
            raise SystemExit(f"--judge ragas can't run: {why}")
        return "offline", why
    items = [r for r in rows if not r["scores"]["expects_refusal"] and r.get("answered_by") != "none"]
    print(f"  ragas judge ({why}, model {ragas_judge.judge_model_name(why)}): {len(items)} answers, "
          f"about {ragas_judge.calls_estimate(len(items), metrics)} judge calls", flush=True)
    js, errs = ragas_judge.evaluate_paced([{"question": r["question"], "answer": r["answer"], "contexts": r.get("contexts"),
                                            "reference": r["expected"]} for r in items], only=metrics, pause_s=pause)
    missing = 0
    for r, j in zip(items, js):
        if j:
            miss = [k for k, v in j.items() if v is None]
            missing += bool(miss)
            # a metric the judge could not score is left out (None), not filled with the offline score,
            # so the judge's averages are the judge's alone
            r["scores"] = {**r["scores_offline"], **{k: None for k in (metrics or scorer.METRICS)}, **j,
                           "judge": f"ragas/{why}", "judge_missing": miss}
    notes = [f"{errs} answer(s) could not be judged; they keep their offline scores" if errs else "",
             f"{missing} answer(s) had a metric the judge couldn't score (left out of its average)" if missing else ""]
    note = "; ".join(n for n in notes if n) or None
    return "ragas", note


def summarise(name: str, rows: list[dict], endpoint: str, judge_used: str, judge_note: str | None,
              live: bool, max_fallback: float) -> dict:
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
    gens, who = defaultdict(int), defaultdict(int)
    for r in rows:
        gens[r["generator"] or "none"] += 1
        who[r.get("answered_by") or "none"] += 1
    need = [r for r in rows if not r["scores"]["expects_refusal"] and (r.get("answered_by") or "none") != "none"]
    model_rows = [r for r in rows if r.get("live_llm")]
    fallback_rows = [r for r in need if not r.get("live_llm")]
    refusal_rows = [r for r in rows if r["scores"]["expects_refusal"]]
    fb_share = len(fallback_rows) / len(need) if need else 0.0
    valid = bool(model_rows) and fb_share <= max_fallback
    run = {"set": name, "judge": judge_used, "judge_note": judge_note, "endpoint": endpoint, "ts": time.time(),
           "mode": "live" if live else "standard",
           "generators": dict(gens), "answered_by": dict(who),
           "model_answers": len(model_rows), "fallback_answers": len(fallback_rows),
           "fallback_share": round(fb_share, 4), "valid_for_model_metrics": valid,
           "summary": scorer.aggregate(rows),
           "summary_model": scorer.aggregate(model_rows + refusal_rows) if model_rows else None,
           "summary_fallback": scorer.aggregate(fallback_rows) if fallback_rows else None,
           "summary_offline": scorer.aggregate([{**r, "scores": r["scores_offline"]} for r in rows]),
           "by_category": {c: scorer.aggregate(rs) for c, rs in sorted(by_cat.items())},
           "by_category_model": {c: scorer.aggregate([r for r in rs if r.get("live_llm") or r["scores"]["expects_refusal"]])
                                 for c, rs in sorted(by_cat.items())
                                 if any(r.get("live_llm") or r["scores"]["expects_refusal"] for r in rs)},
           "cost_usd": round(sum(r["cost_usd"] or 0 for r in rows), 6),
           "latency_ms_p50": sorted(r["latency_ms"] for r in rows)[len(rows) // 2] if rows else None,
           "settings": {"retrieval_mode": settings.retrieval_mode, "reranker": settings.reranker,
                        "model_order": settings.model_order, "groq": bool(settings.groq_api_key),
                        "groq_model": settings.groq_model, "groq_fast_model": settings.groq_fast_model,
                        "groq_reasoning_effort": settings.groq_reasoning_effort,
                        "gemini": bool(settings.gemini_api_key), "router": settings.router,
                        "crag_grader": settings.crag_grader, "grounding_action": settings.grounding_action},
           "rows": rows}
    return run


def fmt(v):
    return "  -  " if v is None else f"{v:.3f}"


def _metrics_block(s: dict, indent: str = "  "):
    for m in scorer.METRICS:
        print(f"{indent}{m:20} {fmt(s[m])}   (n={s[m + '_n']})")
    print(f"{indent}{'refusal_accuracy':20} {fmt(s['refusal_accuracy'])}   {'false_refusal_rate':20} {fmt(s['false_refusal_rate'])}")


def show(run: dict):
    s = run["summary"]
    print(f"\n[{run['set']}] {s['n']} questions, judge {run['judge']}"
          + (f" ({run['judge_note']})" if run.get("judge_note") else "") + f", endpoint {run['endpoint']}, "
          f"mode {run.get('mode', 'standard')}")
    print(f"  answers written by: {run.get('answered_by') or run['generators']}")
    n_need = run.get("model_answers", 0) + run.get("fallback_answers", 0)
    if run.get("summary_model") and run.get("model_answers"):
        print(f"  generation metrics on the {run['model_answers']} answers written by a live LLM "
              f"(+ refusal questions, scored by rule):")
        _metrics_block(run["summary_model"], "    ")
    if run.get("fallback_answers"):
        print(f"  {run['fallback_answers']} of {n_need} answers came from a fallback, not the model; their scores, apart:")
        _metrics_block(run["summary_fallback"], "    ")
    print("  all answers together:")
    _metrics_block(s, "    ")
    bc = run.get("by_category_model") if run.get("model_answers") else run["by_category"]
    print("  by category" + (" (model answers)" if run.get("model_answers") else "") + ": "
          + "; ".join(f"{c} corr {fmt(a['answer_correctness'])} faith {fmt(a['faithfulness'])}" for c, a in bc.items()))
    share = run.get("fallback_share", 0)
    if n_need and (share > 0.10 or not run.get("model_answers")):
        print("\n" + "#" * 78)
        print(f"  WARNING: {run.get('fallback_answers', 0)} of {n_need} answers ({share:.0%}) were NOT written by an LLM.")
        print("  The 'all answers' numbers describe the extractive fallback, not GPT-OSS. Don't report them as")
        print("  model metrics. Use --live (pacing, waits, resume) and check the provider's rate limits.")
        print("#" * 78)


def evaluate_set(name: str, qs: list[dict], endpoint: str, judge: str, progress: bool = True, **kw) -> dict:
    """Kept for callers of the phase 6 API: answer and score one set."""
    rows, _ = answer_all(name, qs, endpoint, kw.get("live", False), kw.get("pause", 0), kw.get("max_attempts", 1),
                         False, False)
    used, note = judge_rows(rows, judge, kw.get("metrics"), kw.get("judge_pause", 0))
    return summarise(name, rows, endpoint, used, note, kw.get("live", False), kw.get("max_fallback", 0.1))


def finish(run: dict, a, floors: dict) -> bool:
    show(run)
    path = None if a.no_save else runs.save(run)
    base_p = Path(a.baseline) if a.baseline else runs.previous(run["set"], run["judge"], before=path)
    base = runs.load(base_p) if base_p and base_p.exists() else None
    key = "summary_model" if run.get("mode") == "live" and run.get("summary_model") else "summary"
    cmp = runs.check(run[key], (base or {}).get(key) or (base or {}).get("summary"), a.max_drop, floors)
    print(f"\n  vs {'baseline ' + base_p.name if base else 'no earlier run (first run is the baseline)'}:")
    print("  " + runs.table(cmp).replace("\n", "\n  "))
    if path:
        run["comparison"] = {**cmp, "baseline": base_p.name if base else None}
        path.write_text(json.dumps(run, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        (path.parent / f"latest-{run['set']}-{run['judge']}.json").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"  saved {path}")
    if not cmp["ok"]:
        print("  FAILED: " + "; ".join(cmp["failures"]))
    return cmp["ok"]


def main(a=None):
    a = a or A or parse_args()
    judge = a.judge or settings.eval_judge
    metrics = tuple(m.strip() for m in a.judge_metrics.split(",") if m.strip()) or None
    judge_pause = a.judge_pause if a.judge_pause is not None else (4.0 if a.live or a.rejudge else 0.0)
    floors = {k: float(v) for k, v in (f.split("=", 1) for f in a.floor)}

    if a.rejudge:
        run = json.loads(Path(a.rejudge).read_text(encoding="utf-8"))
        rows = run["rows"]
        if not any(r.get("contexts") for r in rows):
            raise SystemExit("this run file has no saved contexts (made before the live eval); answer again first")
        for r in rows:
            r["scores"] = dict(r["scores_offline"])
        used, note = judge_rows(rows, "ragas" if judge == "auto" else judge, metrics, judge_pause)
        run = summarise(run["set"], rows, run["endpoint"], used, note, run.get("mode") == "live", a.max_fallback)
        ok = finish(run, a, floors)
        sys.exit(0 if ok else 1)

    if a.live:
        from app.llm.router import models
        r = models()
        if not r:
            raise SystemExit("--live needs a model: set GROQ_API_KEY (pip install groq) and/or GEMINI_API_KEY "
                             "(pip install google-genai). No questions were asked.")
        p = r.primary
        print(f"live run: answers by {p.name} {p.model} (fast {p.fast_model}); order {settings.model_order}; "
              f"router {settings.router}, grader {settings.crag_grader}; reasoning effort "
              f"{settings.groq_reasoning_effort or 'provider default'}")
    pause = a.pause if a.pause is not None else (20.0 if a.live else 0.0)
    sets = []
    sub = bool(a.ids or a.limit or a.category)
    if a.set in ("test", "both", "all"):
        sets.append(("test-subset" if sub else "test128", load_questions(settings.qa_path)))
    if a.set in ("holdout", "both", "all"):
        sets.append(("holdout-subset" if sub else "holdout30", load_questions(settings.answer_holdout_path)))
    if a.set in ("holdout120", "all"):
        sets.append(("holdout120-subset" if sub else "holdout120", load_questions(settings.holdout120_path)))
    ok_all, exit_code = True, 0
    for name, qs in sets:
        if a.ids:
            want = set(a.ids.split(","))
            qs = [q for q in qs if q["id"] in want]
        if a.category:
            qs = [q for q in qs if q["category"] == a.category]
        if a.limit:
            qs = qs[: a.limit]
        if not qs:
            continue
        if a.endpoint == "ask":
            name += "-ask"
        if a.live:
            name += "-live"
            print(f"\n[{name}] {len(qs)} questions, {pause:.0f}s between questions")
        rows, finished = answer_all(name, qs, a.endpoint, a.live, pause, a.max_attempts, a.resume, not a.no_save)
        if not finished:
            sys.exit(3)
        used, note = judge_rows(rows, judge, metrics, judge_pause)
        run = summarise(name, rows, a.endpoint, used, note, a.live, a.max_fallback)
        ok_all &= finish(run, a, floors)
        if a.live and not run["valid_for_model_metrics"]:
            print(f"  NOT VALID FOR MODEL METRICS: fallback share {run['fallback_share']:.0%} is above "
                  f"--max-fallback {a.max_fallback:.0%}")
            exit_code = 2
        if not a.no_save:
            pp = progress_path(name, a.endpoint)
            if pp.exists():
                pp.unlink()
    sys.exit(exit_code or (0 if ok_all else 1))


if __name__ == "__main__":
    main()
