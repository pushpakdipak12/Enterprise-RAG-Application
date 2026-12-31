"""Saved answer-eval runs and the regression check.

Each run is saved as EVAL_RUNS_DIR/answers-<set>-<judge>-<UTC time>.json, and copied to
latest-<set>-<judge>.json (which /metrics exposes as rag_eval_score). The baseline for a new run is
the newest earlier run of the same question set and judge (or a file given with --baseline).

check() compares two summaries metric by metric. A run fails when a metric fell by more than
`max_drop` (absolute, default 0.03) from the baseline, or is below its floor (`floors`, e.g.
{"faithfulness": 0.7}). The exit code of scripts/eval_answers.py is 1 on failure, so CI can gate on it.
"""
from __future__ import annotations
import json, shutil, time
from pathlib import Path

from ..config import settings
from .scorer import METRICS

GATED = METRICS + ("refusal_accuracy",)
LOWER_IS_BETTER = {"false_refusal_rate"}


def save(run: dict, runs_dir: Path | None = None) -> Path:
    d = Path(runs_dir or settings.eval_runs_dir)
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(run.get("ts") or time.time()))
    p = d / f"answers-{run['set']}-{run['judge']}-{stamp}.json"
    p.write_text(json.dumps(run, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    shutil.copyfile(p, d / f"latest-{run['set']}-{run['judge']}.json")
    return p


def previous(set_name: str, judge: str, before: Path | None = None, runs_dir: Path | None = None) -> Path | None:
    d = Path(runs_dir or settings.eval_runs_dir)
    files = sorted(d.glob(f"answers-{set_name}-{judge}-*.json")) if d.exists() else []
    if before is not None:
        files = [f for f in files if f.name < before.name]
    return files[-1] if files else None


def load(p: Path) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def check(current: dict, baseline: dict | None, max_drop: float = 0.03, floors: dict | None = None) -> dict:
    """Per-metric comparison; ok is False when any metric regressed past max_drop or a floor."""
    rows, failures = [], []
    metrics = list(GATED) + ["false_refusal_rate"]
    for m in metrics:
        cur = current.get(m)
        base = (baseline or {}).get(m)
        delta = round(cur - base, 4) if isinstance(cur, (int, float)) and isinstance(base, (int, float)) else None
        bad = False
        if delta is not None:
            bad = (delta > max_drop) if m in LOWER_IS_BETTER else (delta < -max_drop)
        floor = (floors or {}).get(m)
        below = floor is not None and isinstance(cur, (int, float)) and (
            cur > floor if m in LOWER_IS_BETTER else cur < floor)
        if bad:
            failures.append(f"{m} {'rose' if m in LOWER_IS_BETTER else 'fell'} by {abs(delta):.3f} "
                            f"({base:.3f} -> {cur:.3f}, limit {max_drop})")
        if below:
            failures.append(f"{m} {cur:.3f} is {'above' if m in LOWER_IS_BETTER else 'below'} the floor {floor}")
        rows.append({"metric": m, "baseline": base, "current": cur, "delta": delta, "regressed": bad, "below_floor": below})
    return {"ok": not failures, "failures": failures, "rows": rows, "max_drop": max_drop, "floors": floors or {}}


def table(cmp: dict) -> str:
    lines = [f"{'metric':22} {'baseline':>9} {'current':>9} {'change':>8}"]
    for r in cmp["rows"]:
        f = lambda v: "-" if v is None else f"{v:.3f}"  # noqa: E731
        d = "-" if r["delta"] is None else f"{r['delta']:+.3f}"
        flag = "  REGRESSED" if r["regressed"] else ("  BELOW FLOOR" if r["below_floor"] else "")
        lines.append(f"{r['metric']:22} {f(r['baseline']):>9} {f(r['current']):>9} {d:>8}{flag}")
    return "\n".join(lines)


# ------------------------------------------------------------------ retrieval and routing runs
# scripts/eval_retrieval.py and scripts/eval_agent.py save a compact run (metrics, no per-question
# rankings) to EVAL_RUNS_DIR/<kind>/<kind>-<set>-<UTC time>.json, so the dashboard's Evaluation tab
# can show them next to the answer runs, with history. They live in a subfolder so the answer-run
# readers (Quality tab, /metrics, the regression gate) never mistake them for answer runs.
KINDS = ("retrieval", "routing")


def save_kind(kind: str, run: dict, runs_dir: Path | None = None) -> Path:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    d = Path(runs_dir or settings.eval_runs_dir) / kind
    d.mkdir(parents=True, exist_ok=True)
    run = {"kind": kind, "ts": time.time(), **run}
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(run["ts"]))
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(run.get("set") or "test"))
    p = d / f"{kind}-{safe}-{stamp}.json"
    p.write_text(json.dumps(run, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return p


def list_kind(kind: str, runs_dir: Path | None = None) -> list[Path]:
    d = Path(runs_dir or settings.eval_runs_dir) / kind
    return sorted(d.glob(f"{kind}-*.json")) if d.exists() else []
