"""Document metadata: the RBI corpus catalog (shared by every tenant) and the
tenant-private catalog (tenant_docs/catalog.json), turned into one list of records
with the access and version fields that go on every chunk."""
from __future__ import annotations
import json
from pathlib import Path

from ..config import settings


def load_catalog(path: Path) -> dict[str, dict]:
    """doc_id -> catalog record, with a per-topic `version` number added
    (1 = oldest document in that topic's chain, by issue date)."""
    docs = json.loads(Path(path).read_text(encoding="utf-8"))["documents"]
    by_topic: dict[tuple, list[dict]] = {}
    for d in docs:
        by_topic.setdefault((d.get("tenant_id", "shared"), d["topic"]), []).append(d)
    for chain in by_topic.values():
        chain.sort(key=lambda d: (d["issue_date"], d["doc_id"]))
        for i, d in enumerate(chain, 1):
            d["version"] = i
    return {d["doc_id"]: d for d in docs}


def _with_access_and_validity(cat: dict[str, dict], tenant_id: str | None, base_dir: Path) -> list[dict]:
    from ..security.directory import TIER_CLEARANCE
    from ..security.policy import day, OPEN_END
    out = []
    for d in cat.values():
        d = dict(d)
        d["tenant_id"] = str(d.get("tenant_id") or tenant_id or settings.shared_tenant_id)
        d.setdefault("min_clearance", TIER_CLEARANCE.get(d["access_tier"], 5))
        d.setdefault("acl_roles", ["*"])
        d["private"] = d["tenant_id"] != settings.shared_tenant_id
        d["path"] = str((base_dir / d["file"]).resolve())
        # validity window: from the issue date until the replacement took effect
        d["valid_from_day"] = day(d["issue_date"])
        d["effective_from_day"] = day(d.get("effective_date")) if d.get("effective_date") else None
        rep = cat.get(d.get("superseded_by") or "")
        if rep:
            d["superseded_on"] = rep.get("effective_date") or rep["issue_date"]
            d["superseded_by_ref"] = rep["ref_no"]
            d["valid_to_day"] = day(d["superseded_on"])
        else:
            d["superseded_on"], d["superseded_by_ref"], d["valid_to_day"] = None, None, OPEN_END
        out.append(d)
    return out


def load_all_documents() -> list[dict]:
    """Shared RBI documents + tenant-private documents, each with tenant_id, min_clearance,
    acl_roles, an absolute path and its validity window (valid_from_day .. valid_to_day)."""
    docs = _with_access_and_validity(load_catalog(settings.catalog_path), settings.shared_tenant_id,
                                     settings.docs_dir.parent)
    if settings.tenant_catalog_path.exists():
        docs += _with_access_and_validity(load_catalog(settings.tenant_catalog_path), None,
                                          settings.tenant_catalog_path.parent)
    return sorted(docs, key=lambda d: (d["tenant_id"] != settings.shared_tenant_id, d["tenant_id"], d["doc_id"]))


def doc_key(d: dict) -> str:
    return f"{d['tenant_id']}/{d['doc_id']}"
