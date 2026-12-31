"""Tenants, roles, users and the tenant/role/topic ACL, read from the Postgres seed CSVs
(../synthetic-rbi/sql/data). The same rows are in the `bank` schema when you load the
database, so the app and SQL agree on who may read what.

- roles.csv              role_code -> clearance_level (1..5)
- tenants.csv            6 fictional regulated entities
- app_users.csv          236 employees with a tenant and a role
- tenant_document_acl.csv  (tenant, role, topic) -> can_read; it already encodes which
                         topics apply to which kind of entity (an NBFC topic is closed to a bank)
"""
from __future__ import annotations
import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..config import settings

# access tier -> lowest clearance that may read it (restricted = fraud, cyber, outsourcing)
TIER_CLEARANCE = {"general": 1, "restricted": 4}


@dataclass(frozen=True)
class User:
    user_id: int
    tenant_id: str
    employee_code: str
    full_name: str
    email: str
    role: str
    department: str
    is_active: bool


class Directory:
    def __init__(self, data_dir: Path):
        rd = lambda name: list(csv.DictReader(open(Path(data_dir) / name, newline="", encoding="utf-8")))
        self.roles = {r["role_code"]: {"name": r["role_name"], "clearance": int(r["clearance_level"]),
                                       "description": r["description"]} for r in rd("roles.csv")}
        self.tenants = {r["tenant_id"]: {"code": r["code"], "name": r["legal_name"],
                                         "entity_type": r["entity_type"], "status": r["status"]}
                        for r in rd("tenants.csv")}
        self.users = {int(r["user_id"]): User(int(r["user_id"]), r["tenant_id"], r["employee_code"],
                                              r["full_name"], r["email"], r["role_code"], r["department"],
                                              r["is_active"].lower() == "true")
                      for r in rd("app_users.csv")}
        self.acl: dict[tuple[str, str], set[str]] = {}
        self.topics: set[str] = set()
        for r in rd("tenant_document_acl.csv"):
            self.topics.add(r["topic"])
            key = (r["tenant_id"], r["role_code"])
            self.acl.setdefault(key, set())
            if r["can_read"].lower() == "true":
                self.acl[key].add(r["topic"])

    def clearance(self, role: str) -> int:
        return self.roles[role]["clearance"]

    def readable_topics(self, tenant_id: str, role: str) -> set[str]:
        return set(self.acl.get((str(tenant_id), role), set()))

    def tenant_by_code(self, code: str) -> str | None:
        return next((t for t, v in self.tenants.items() if v["code"] == code), None)


@lru_cache(maxsize=4)
def _load(path: str) -> Directory:
    return Directory(Path(path))


def directory() -> Directory:
    return _load(str(settings.directory_dir))
