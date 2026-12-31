"""Append-only audit log (data/audit_log.jsonl): one entry per query, login and denied access.

A query entry records who asked (user, tenant, role), what version scope was used and which
doc_ids were returned and cited, with the trace id to open the full trace. The question text is
kept for the auditor, PII-masked (phase 5): every string field goes through `pii.mask` before
it is written, and `question_sha256` is the hash of the masked question, so even the hash can't
be used to confirm a guessed PAN or phone number. The request id ties an entry to the gateway.
"""
from __future__ import annotations
import hashlib, json, threading, time

from ..config import settings

_LOCK = threading.Lock()


def _mask(value):
    from ..safety.pii import mask_obj
    return mask_obj(value)


def write(action: str, **fields) -> dict:
    from ..tracing import current_request_id
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": action, **fields}
    rec.setdefault("request_id", current_request_id())
    rec = {k: _mask(v) for k, v in rec.items()}
    if rec.get("question") is not None:
        rec["question_sha256"] = hashlib.sha256(rec["question"].encode("utf-8")).hexdigest()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with _LOCK, open(settings.audit_log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    return rec


def read(tenant_id: str | None = None, limit: int = 100) -> list[dict]:
    if not settings.audit_log_path.exists():
        return []
    out = []
    with open(settings.audit_log_path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if tenant_id is None or str(r.get("tenant_id")) == str(tenant_id):
                out.append(r)
    return out[-limit:]
