"""Score sampled live answers with the ragas judge (faithfulness), next to the offline score.

    python3 scripts/score_live.py              # up to 50 samples not yet judged, all banks
    python3 scripts/score_live.py --limit 200

The app samples live answers (ONLINE_EVAL_SAMPLE_RATE, plus every thumbs-down) into the ops
database and scores them at once with the offline scorer. This script adds the judge's faithfulness
(ragas, Groq or Gemini as judge; see app/quality/ragas_judge.py) to the samples that don't have one.
Without ragas or a key it says so and changes nothing. Read the results with GET /api/quality/samples.
The samples hold questions, answers and passages: they go to the judge's provider.
"""
from __future__ import annotations
import argparse, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.observability import opsdb  # noqa: E402
from app.quality import ragas_judge  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=50)
    a = ap.parse_args()
    ok, why = ragas_judge.available()
    rows = opsdb.samples(None, a.limit, unjudged=True, with_text=True)
    if not ok:
        print(f"judge not available: {why}. {len(rows)} sample(s) keep their offline score only.")
        return
    if not rows:
        print("no samples waiting for the judge")
        return
    out = ragas_judge.evaluate([{"question": r["question"], "answer": r["answer"], "contexts": r["contexts"]}
                                for r in rows], only=("faithfulness",))
    for r, s in zip(rows, out):
        opsdb.set_judge(r["trace_id"], s.get("faithfulness"), f"ragas/{why}")
    pairs = [(r["faithfulness"], s.get("faithfulness")) for r, s in zip(rows, out) if s.get("faithfulness") is not None]
    print(f"judged {len(rows)} sample(s) with ragas/{why}")
    if pairs:
        off = sum(p[0] or 0 for p in pairs) / len(pairs)
        jud = sum(p[1] for p in pairs) / len(pairs)
        print(f"mean faithfulness: offline {off:.3f}, judge {jud:.3f} (n={len(pairs)})")


if __name__ == "__main__":
    main()
