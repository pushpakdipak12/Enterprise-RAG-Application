"""Print one trace as a stage table.  python scripts/show_trace.py <trace_id>  (no id = latest)"""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402,F401  (sets RAG_TRACE_FILE)
from app.tracing import load_trace, _trace_file  # noqa: E402


def latest_trace_id() -> str | None:
    tid = None
    with open(_trace_file(), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("type") == "trace" and r.get("kind") == "ask":
                tid = r["trace_id"]
    return tid


tid = sys.argv[1] if len(sys.argv) > 1 else latest_trace_id()
recs = load_trace(tid) if tid else []
if not recs:
    sys.exit(f"trace {tid} not found")
spans = [r for r in recs if r["type"] == "span"]
depth = {}
for s in spans:
    depth[s["span_id"]] = depth.get(s["parent_id"], -1) + 1
head = next((r for r in recs if r["type"] == "trace"), {})
print(f"trace {tid}  tenant {head.get('tenant_id')}  role {head.get('role')}  user {head.get('user_id')}")
for s in spans:
    mark = {"ok": "ok", "error": "ERROR", "fallback": "FALLBACK", "skipped": "skipped"}.get(s["status"], s["status"])
    print(f"{'  ' * depth[s['span_id']]}{s['stage']:<28} {mark:<9} {s['latency_ms']:>8} ms  {json.dumps(s['meta'])}")
    if s.get("error"):
        print(f"{'  ' * depth[s['span_id']]}  -> {s['error'].splitlines()[0]}")
