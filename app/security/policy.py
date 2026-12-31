"""Access and version rules, applied INSIDE Qdrant as payload filters on every query
(dense, BM25, exact-ID lookup, scroll). Nothing is filtered after ranking, so a chunk a
user may not read never enters the candidate list, the reranker, the prompt or the trace.

Access (all must hold):
  tenant_id     in {shared, the user's tenant}         tenant isolation
  topic         in the user's readable topics           tenant_document_acl (tenant, role, topic)
  min_clearance <= the user's role clearance            RBAC: restricted = 4, private docs set their own
  acl_roles     contains the user's role or "*"         per-document ACL (private documents)
  is_latest     true                                    older file revisions are kept for audit only

Versions (VersionSpec):
  current  status not in {superseded, withdrawn}        default
  as_of D  valid_from_day <= D < valid_to_day           a superseded circular counts until its
                                                        replacement took effect
  all      no version condition                         history questions, audit

`can_read` is the same access rule in Python, used for document-level metadata (the
reference-number index) and by the tests to check the Qdrant filter point by point.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from datetime import date, datetime

from qdrant_client import models

from ..config import settings
from .principal import Principal

OLD_STATUSES = ["superseded", "withdrawn"]
OPEN_END = 999_999  # valid_to_day of a document nobody replaced
_EPOCH = date(1970, 1, 1).toordinal()

# phrases that ask for an earlier version: they widen VERSION_MODE=auto from current to all
_WIDEN = re.compile(r"\b(original|originally|earlier|previous|previously|used to|history|historical|"
                    r"superseded|repealed|withdrawn|old(?:er)? (?:version|rule|limit|circular|direction)s?|"
                    r"what (?:was|were) .{0,80}\band what is it now)\b", re.I)
_MONTHS = "january february march april may june july august september october november december".split()
_AS_OF = re.compile(r"\bas (?:of|on|at)\s+(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s+\d{4}|[A-Za-z]+\s+\d{1,2}"
                    r"(?:st|nd|rd|th)?,?\s+\d{4}|\d{4}-\d{2}-\d{2}|[A-Za-z]+\s+\d{4})", re.I)


def day(d: str | date | None) -> int | None:
    if not d:
        return None
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return d.toordinal() - _EPOCH


def from_day(n: int) -> str:
    return date.fromordinal(n + _EPOCH).isoformat()


def corpus_day() -> int:
    return day(settings.corpus_date)


# ---------------------------------------------------------------- versions

@dataclass(frozen=True)
class VersionSpec:
    mode: str = "current"        # current | as_of | all
    as_of: str | None = None     # ISO date for as_of
    source: str = "default"      # default | request | question | history_cue | named_document

    def public(self) -> dict:
        return {"mode": self.mode, "as_of": self.as_of, "source": self.source}


def parse_date(text: str) -> date | None:
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.strip().replace(",", ""))
    for fmt in ("%Y-%m-%d", "%B %d %Y", "%d %B %Y", "%b %d %Y", "%d %b %Y"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    m = re.fullmatch(r"([A-Za-z]+) (\d{4})", t)  # "March 2024" -> last day of that month
    if m and m.group(1).lower() in _MONTHS:
        mo, yr = _MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))
        nxt = date(yr + (mo == 12), mo % 12 + 1, 1)
        return date.fromordinal(nxt.toordinal() - 1)
    return None


def as_of_in_question(question: str) -> date | None:
    m = _AS_OF.search(question or "")
    return parse_date(m.group(1)) if m else None


def asks_for_history(question: str) -> bool:
    return bool(_WIDEN.search(question or ""))


def resolve_version(question: str, version: str | None = None, as_of: str | None = None) -> VersionSpec:
    """The request's choice wins; otherwise VERSION_MODE (auto reads the question)."""
    if as_of:
        return VersionSpec("as_of", date.fromisoformat(str(as_of)[:10]).isoformat(), "request")
    if version in ("current", "all"):
        return VersionSpec(version, None, "request")
    mode = (version or settings.version_mode or "auto").lower()
    if mode in ("current", "all"):
        return VersionSpec(mode, None, "default")
    d = as_of_in_question(question)
    if d and day(d) < corpus_day():
        return VersionSpec("as_of", d.isoformat(), "question")
    if asks_for_history(question):
        return VersionSpec("all", None, "history_cue")
    return VersionSpec("current", None, "default")


def version_conditions(v: VersionSpec) -> tuple[list, list]:
    """(must, must_not) conditions for a version spec."""
    if v.mode == "current":
        return [], [models.FieldCondition(key="status", match=models.MatchAny(any=OLD_STATUSES))]
    if v.mode == "as_of":
        d = day(v.as_of)
        return [models.FieldCondition(key="valid_from_day", range=models.Range(lte=d)),
                models.FieldCondition(key="valid_to_day", range=models.Range(gt=d))], []
    return [], []


def status_at(p: dict, v: VersionSpec | None) -> str:
    """A document's status on the version spec's date (the stored status is as of CORPUS_DATE)."""
    st = p.get("status", "")
    if not v or v.mode != "as_of" or st in ("press_release", "draft_not_in_force"):
        return st
    d = day(v.as_of)
    if p.get("valid_to_day", OPEN_END) <= d:
        return "withdrawn" if st == "withdrawn" else "superseded"
    eff = p.get("effective_from_day")
    if eff is not None and eff > d:
        return "issued_not_yet_effective"
    return "current" if p.get("kind") == "FAQ" or p.get("doc_type") == "FAQ" else "in_force"


def version_ok(p: dict, v: VersionSpec) -> bool:
    if v.mode == "current":
        return p.get("status") not in OLD_STATUSES
    if v.mode == "as_of":
        d = day(v.as_of)
        return p.get("valid_from_day", 0) <= d < p.get("valid_to_day", OPEN_END)
    return True


# ---------------------------------------------------------------- access

class NoAccess(Exception):
    """The principal can read no documents at all (e.g. SUPER_ADMIN by design)."""


def access_conditions(pr: Principal) -> list:
    if not pr.system and not pr.topics:
        raise NoAccess(f"role {pr.role} has no document access in tenant {pr.tenant_id}")
    tenants = [settings.shared_tenant_id] if pr.system else [settings.shared_tenant_id, str(pr.tenant_id)]
    must = [
        models.FieldCondition(key="tenant_id", match=models.MatchAny(any=tenants)),
        models.FieldCondition(key="min_clearance", range=models.Range(lte=pr.clearance)),
        models.FieldCondition(key="is_latest", match=models.MatchValue(value=True)),
    ]
    if not pr.system:
        must += [models.FieldCondition(key="topic", match=models.MatchAny(any=sorted(pr.topics))),
                 models.FieldCondition(key="acl_roles", match=models.MatchAny(any=[pr.role, "*"]))]
    return must


def scope_filter(pr: Principal, v: VersionSpec | None = None) -> models.Filter:
    """The Qdrant filter every query of this request runs with."""
    must = access_conditions(pr)
    must_not: list = []
    if v:
        m, mn = version_conditions(v)
        must += m
        must_not += mn
    return models.Filter(must=must, must_not=must_not or None)


def can_read(pr: Principal, p: dict) -> bool:
    """Python mirror of access_conditions, for a chunk payload or a document record."""
    tenants = {settings.shared_tenant_id} if pr.system else {settings.shared_tenant_id, str(pr.tenant_id)}
    if str(p.get("tenant_id")) not in tenants or p.get("min_clearance", 5) > pr.clearance:
        return False
    if not p.get("is_latest", True):
        return False
    if pr.system:
        return True
    return p.get("topic") in pr.topics and bool({pr.role, "*"} & set(p.get("acl_roles") or []))
