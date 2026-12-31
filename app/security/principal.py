"""Who is asking. Every retrieval runs for a Principal; the API builds it from a verified JWT."""
from __future__ import annotations
from dataclasses import dataclass, field

from ..config import settings
from .directory import directory


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str            # "1".."6", or the shared tenant for the system principal
    role: str
    clearance: int
    topics: frozenset = field(default_factory=frozenset)  # readable topics (tenant_document_acl)
    name: str = ""
    tenant_code: str = ""
    tenant_name: str = ""
    system: bool = False      # offline scripts and tests: shared corpus only, every topic

    @classmethod
    def for_user(cls, user) -> "Principal":
        d = directory()
        t = d.tenants[str(user.tenant_id)]
        return cls(str(user.user_id), str(user.tenant_id), user.role, d.clearance(user.role),
                   frozenset(d.readable_topics(user.tenant_id, user.role)), user.full_name,
                   t["code"], t["name"])

    @classmethod
    def system_principal(cls) -> "Principal":
        """For eval scripts, the CLI and phase 1/2 tests: the shared RBI corpus with full clearance.
        It never sees a tenant's private documents. The API never uses it."""
        return cls("system", settings.shared_tenant_id, "SYSTEM", 5, frozenset(), "system",
                   "SHARED", "Shared RBI corpus", system=True)

    def public(self) -> dict:
        return {"user_id": self.user_id, "name": self.name, "tenant_id": self.tenant_id,
                "tenant_code": self.tenant_code, "tenant_name": self.tenant_name, "role": self.role,
                "clearance": self.clearance, "topics": sorted(self.topics)}
