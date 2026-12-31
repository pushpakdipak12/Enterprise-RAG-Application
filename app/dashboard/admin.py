"""Admin tab reads: the bank's users, the roles, the bank's topic ACL, documents and their versions.

Tenant rules, the same as everywhere else:
- users and the ACL are only those of the caller's bank (from the verified token);
- documents are the shared RBI corpus and the caller's own bank's private documents, never another
  bank's. The admin list shows document metadata only (no text) and says which ones the caller's own
  role may read; document_detail() (the chat's source preview) returns a document only when the
  caller's role may read it (policy.can_read: tenant, topic, clearance, role).
"""
from __future__ import annotations
import json
from functools import lru_cache

from ..config import settings
from ..security import auth, policy
from ..security.directory import directory
from ..security.principal import Principal


def _mask_email(e: str) -> str:
    if not e or "@" not in e:
        return ""
    name, dom = e.split("@", 1)
    return (name[:1] + "***@" + dom) if name else "***@" + dom


def users(pr: Principal) -> dict:
    d = directory()
    demo = {a["username"] for a in auth.demo_logins() if a["tenant_id"] == pr.tenant_id}
    rows = [{"user_id": u.user_id, "employee_code": u.employee_code, "name": u.full_name,
             "email": _mask_email(u.email), "role": u.role, "department": u.department, "active": u.is_active,
             "clearance": d.clearance(u.role), "demo_login": u.employee_code.lower() in demo}
            for u in sorted(d.users.values(), key=lambda u: u.user_id) if u.tenant_id == pr.tenant_id]
    by_role: dict = {}
    for r in rows:
        by_role[r["role"]] = by_role.get(r["role"], 0) + 1
    t = d.tenants[pr.tenant_id]
    return {"tenant_id": pr.tenant_id, "tenant": {"code": t["code"], "name": t["name"],
                                                  "entity_type": t["entity_type"], "status": t["status"]},
            "users": rows, "by_role": by_role, "active": sum(r["active"] for r in rows)}


def roles(pr: Principal) -> dict:
    d = directory()
    counts: dict = {}
    for u in d.users.values():
        if u.tenant_id == pr.tenant_id:
            counts[u.role] = counts.get(u.role, 0) + 1
    return {"roles": [{"role": code, "name": r["name"], "clearance": r["clearance"], "description": r["description"],
                       "users_in_your_bank": counts.get(code, 0),
                       "readable_topics": len(d.readable_topics(pr.tenant_id, code))}
                      for code, r in sorted(d.roles.items(), key=lambda kv: (-kv[1]["clearance"], kv[0]))],
            "tiers": {"general": "clearance 1+", "restricted": "clearance 4+ (fraud, cyber, outsourcing)"}}


def acl(pr: Principal) -> dict:
    d = directory()
    role_codes = sorted(d.roles, key=lambda c: (-d.roles[c]["clearance"], c))
    topics = sorted(d.topics)
    return {"tenant_id": pr.tenant_id, "topics": topics, "roles": role_codes,
            "matrix": {r: sorted(d.readable_topics(pr.tenant_id, r)) for r in role_codes}}


@lru_cache(maxsize=2)
def _registry(path: str, mtime_ns: int) -> dict:
    return json.loads(open(path, encoding="utf-8").read())["docs"]


def registry() -> dict:
    p = settings.registry_path
    if not p.exists():
        return {}
    return _registry(str(p), p.stat().st_mtime_ns)


def _visible(pr: Principal, m: dict) -> bool:
    return str(m.get("tenant_id")) in (settings.shared_tenant_id, str(pr.tenant_id))


def visible_docs(pr: Principal) -> dict:
    """doc_id -> registry record, for the shared corpus and the caller's own bank only.
    (The registry is keyed "<tenant>/<doc_id>"; another bank's records never enter this map.)"""
    return {m.get("doc_id"): m for m in registry().values() if _visible(pr, m)}


def _doc_row(pr: Principal, m: dict) -> dict:
    revs = m.get("revisions") or []
    return {"doc_id": m.get("doc_id"), "ref_no": m.get("ref_no"), "title": m.get("title"), "topic": m.get("topic"),
            "doc_type": m.get("doc_type"), "status": m.get("status"), "access_tier": m.get("access_tier"),
            "min_clearance": m.get("min_clearance"), "acl_roles": m.get("acl_roles"),
            "private": str(m.get("tenant_id")) == str(pr.tenant_id),
            "superseded_by_ref": m.get("superseded_by_ref"), "superseded_on": m.get("superseded_on"),
            "valid_from": policy.from_day(m["valid_from_day"]) if m.get("valid_from_day") is not None else None,
            "valid_to": policy.from_day(m["valid_to_day"]) if m.get("valid_to_day") not in (None, policy.OPEN_END) else None,
            "latest_revision": m.get("latest_revision"), "revisions": len(revs),
            "last_ingested": revs[-1].get("ingested_at") if revs else None,
            "readable_by_you": policy.can_read(pr, m) if pr.topics else False}


def documents(pr: Principal, q: str = "", status: str = "", private: bool | None = None) -> dict:
    reg = visible_docs(pr)
    ql = (q or "").strip().lower()
    rows = []
    for m in reg.values():
        if status and m.get("status") != status:
            continue
        if private is not None and (str(m.get("tenant_id")) == str(pr.tenant_id)) != private:
            continue
        if ql and not any(ql in str(m.get(k) or "").lower() for k in ("doc_id", "ref_no", "title", "topic")):
            continue
        rows.append(_doc_row(pr, m))
    rows.sort(key=lambda r: (not r["private"], r["doc_id"] or ""))
    # version chains: which in-corpus document replaced which
    by_ref = {m.get("ref_no"): m.get("doc_id") for m in reg.values()}
    for r in rows:
        r["superseded_by_doc"] = by_ref.get(r["superseded_by_ref"]) if r["superseded_by_ref"] else None
    statuses: dict = {}
    for r in rows:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    return {"tenant_id": pr.tenant_id, "count": len(rows), "statuses": statuses, "documents": rows}


def document_detail(pr: Principal, doc_id: str) -> dict | None:
    """One document's metadata, revisions and version chain, if this user's role may read it."""
    reg = visible_docs(pr)
    m = reg.get(doc_id)
    if not m or not policy.can_read(pr, m):
        return None
    row = _doc_row(pr, m)
    by_ref = {x.get("ref_no"): x for x in reg.values()}
    chain, seen, cur = [], set(), m
    while cur and cur.get("superseded_by_ref") and cur["superseded_by_ref"] not in seen:   # newer versions
        seen.add(cur["superseded_by_ref"])
        nxt = by_ref.get(cur["superseded_by_ref"])
        chain.append({"ref_no": cur["superseded_by_ref"], "doc_id": nxt.get("doc_id") if nxt else None,
                      "title": nxt.get("title") if nxt else None, "status": nxt.get("status") if nxt else None,
                      "on": cur.get("superseded_on")})
        cur = nxt
    replaces = [{"doc_id": x.get("doc_id"), "ref_no": x.get("ref_no"), "title": x.get("title"), "on": x.get("superseded_on")}
                for x in reg.values() if x.get("superseded_by_ref") == m.get("ref_no")]
    return {**row, "file": (m.get("file") or "").rsplit("/", 1)[-1],
            "revision_history": [{k: r.get(k) for k in ("revision", "chunks", "ingested_at", "file_sha256")}
                                 for r in (m.get("revisions") or [])],
            "newer_versions": chain, "replaces": replaces}
