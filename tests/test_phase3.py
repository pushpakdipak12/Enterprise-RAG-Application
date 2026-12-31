"""Phase 3 tests: tenant isolation, RBAC and document ACLs inside Qdrant, hard versioning,
SHA-256 incremental ingestion, JWT login, audit log and tenant/role on every trace span.
Need the phase 3 index: run `python -m app.ingestion.ingest` first."""
import json, os, shutil, subprocess, sys
from pathlib import Path

import pytest

from app import rag, store
from app.config import settings
from app.retrieval import retriever
from app.security import auth, policy
from app.security.directory import directory
from app.security.policy import VersionSpec, can_read, resolve_version, scope_filter
from app.security.principal import Principal

APP = Path(__file__).resolve().parent.parent
CASH_Q = "What is the internal threshold for escalating a high-value cash deposit?"
WAR_Q = "Within how many hours must the fraud war room be convened?"
RESTRICTED_QS = [
    "What is the time for reporting a fraud to the Reserve Bank after classification?",
    "Within how many hours must a cyber security incident be reported to the Reserve Bank?",
    "Within what time must a service provider report a security breach to the RE?",
    WAR_Q,
]


def P(tenant: str, role: str) -> Principal:
    u = next(u for u in sorted(directory().users.values(), key=lambda u: u.user_id)
             if u.tenant_id == tenant and u.role == role and u.is_active)
    return Principal.for_user(u)


def tenant_code(t: str) -> str:
    return directory().tenants[t]["code"]


@pytest.fixture(scope="module")
def all_points():
    return store.scroll_all()


# ---------------------------------------------------------------- tenant isolation

def test_qdrant_filter_equals_the_policy_for_every_tenant_and_role(all_points):
    """Exhaustive: for each of the 60 (tenant, role) pairs, the points Qdrant's filter returns are
    exactly the points the Python policy allows, and none belongs to another tenant."""
    d = directory()
    assert any(p.payload["private"] for p in all_points)
    checked = 0
    for t in d.tenants:
        for role in d.roles:
            pr = P(t, role) if any(u.tenant_id == t and u.role == role for u in d.users.values()) else None
            if pr is None:
                continue
            if not pr.topics:
                with pytest.raises(policy.NoAccess):
                    scope_filter(pr)
                continue
            got = {str(p.id) for p in store.scroll_all(scope_filter(pr, VersionSpec("all")))}
            want = {str(p.id) for p in all_points if can_read(pr, p.payload)}
            assert got == want, (t, role)
            tenants = {p.payload["tenant_id"] for p in all_points if str(p.id) in got}
            assert tenants <= {settings.shared_tenant_id, t}, (t, role, tenants)
            checked += 1
    assert checked >= 50


def test_a_tenant_never_retrieves_another_tenants_private_chunks():
    codes = {t: tenant_code(t) for t in directory().tenants}
    for t, code in codes.items():
        for q in (CASH_Q, WAR_Q):
            r = rag.answer(q, principal=P(t, "COMPLIANCE_OFFICER"))
            tenants = {h["tenant_id"] for h in r["retrieved"]}
            assert tenants <= {settings.shared_tenant_id, t}, (code, q, tenants)
            # positive control: the tenant's own private document comes first
            assert r["retrieved"][0]["doc_id"].startswith(code + "-"), (code, r["retrieved"][0])
            blob = json.dumps(r)
            for other_t, other in codes.items():
                if other_t != t:
                    assert other + "-" not in blob and f"({other})" not in blob, (code, other)


def test_system_principal_sees_only_the_shared_corpus():
    r = retriever.retrieve(CASH_Q, 10)
    assert r.hits and all(h.payload["tenant_id"] == settings.shared_tenant_id for h in r.hits)


def test_filters_are_sent_to_every_qdrant_call(monkeypatch):
    """The access filter goes into each query_points / scroll call, not applied after ranking."""
    c = store.get_client()
    calls = []
    orig_q, orig_s = c.query_points, c.scroll

    def q(*a, **kw):
        calls.append(("query", kw.get("query_filter")))
        return orig_q(*a, **kw)

    def s(*a, **kw):
        calls.append(("scroll", kw.get("scroll_filter")))
        return orig_s(*a, **kw)
    monkeypatch.setattr(c, "query_points", q)
    monkeypatch.setattr(c, "scroll", s)
    retriever.retrieve("What is the subject of RBI/2025-26/SYN-038 and the cooling-off period?", 6,
                       principal=P("2", "BRANCH_OPS"))
    assert len(calls) >= 3
    for kind, f in calls:
        keys = {getattr(c_, "key", None) for c_ in (f.must if f else [])}
        assert {"tenant_id", "min_clearance", "is_latest", "topic", "acl_roles"} <= keys, (kind, keys)


# ---------------------------------------------------------------- roles and document ACLs

def test_a_role_never_retrieves_documents_above_its_level():
    d = directory()
    for t in ("1", "2", "3"):
        for role in ("BRANCH_OPS", "BRANCH_MANAGER", "CREDIT_MANAGER", "GRIEVANCE_OFFICER"):
            if not any(u.tenant_id == t and u.role == role for u in d.users.values()):
                continue
            pr = P(t, role)
            for q in RESTRICTED_QS:
                r = retriever.retrieve(q, 10, principal=pr)
                for h in r.hits:
                    assert h.payload["min_clearance"] <= pr.clearance, (t, role, q, h.doc_id)
                    assert h.payload["access_tier"] != "restricted", (t, role, q, h.doc_id)
                    assert h.payload["topic"] in pr.topics


def test_document_acl_is_narrower_than_the_topic_acl():
    """PRINCIPAL_OFFICER may read the FRM topic (clearance 4) but is not on the playbook's ACL."""
    po = P("1", "PRINCIPAL_OFFICER")
    assert "FRM" in po.topics and po.clearance >= 4
    r = retriever.retrieve(WAR_Q, 10, principal=po)
    assert "TRNG-PB-FRM-2026" not in [h.doc_id for h in r.hits]
    r = retriever.retrieve(WAR_Q, 10, principal=P("1", "RISK_ANALYST"))
    assert r.hits[0].doc_id == "TRNG-PB-FRM-2026"


def test_named_restricted_circular_is_refused_for_a_low_role():
    a = rag.answer("What is the subject of RBI/2026-27/SYN-013?", principal=P("1", "BRANCH_OPS"))
    assert not a["knows"] and a["retrieval"]["reason"] == "not_permitted"
    assert "not available to your role" in a["answer"] and a["citations"] == []
    b = rag.answer("What is the subject of RBI/2026-27/SYN-013?", principal=P("1", "RISK_ANALYST"))
    assert b["knows"] and b["citations"][0]["doc_id"] == "SYNDOC-110"


def test_permission_question_from_the_test_set_gets_no_fraud_documents():
    q = "As a branch operations user (role BRANCH_OPS), what is the fraud reporting timeline to RBI?"
    r = rag.answer(q, principal=P("1", "BRANCH_OPS"))
    assert not any(h["doc_id"] in ("SYNDOC-092", "SYNDOC-110", "TRNG-PB-FRM-2026") for h in r["retrieved"])


def test_super_admin_has_no_document_access():
    a = rag.answer("What is the cooling-off period for digital loans?", principal=P("1", "SUPER_ADMIN"))
    assert not a["knows"] and a["retrieval"]["reason"] == "no_access" and a["retrieved"] == []


# ---------------------------------------------------------------- hard versioning

CTR_Q = "What is the due date for the Cash Transaction Report under the KYC Master Direction?"
OLD_KYC = {"SYNDOC-004", "SYNDOC-025", "SYNDOC-072"}  # replaced by SYNDOC-095 on 2025-08-23


def test_version_resolution():
    assert resolve_version("What is the limit now?") == VersionSpec("current", None, "default")
    assert resolve_version("What was it under the original 2022 Master Direction?").mode == "all"
    v = resolve_version("As of March 1, 2024, what was the CTR due date?")
    assert (v.mode, v.as_of, v.source) == ("as_of", "2024-03-01", "question")
    assert resolve_version("As of December 27, 2026, what is X?").mode == "current"  # = corpus date
    assert resolve_version("anything", as_of="2023-06-30") == VersionSpec("as_of", "2023-06-30", "request")
    assert resolve_version("original rule?", version="current").mode == "current"


def test_superseded_circulars_are_excluded_by_default(all_points):
    for q in (CTR_Q, "What is the cooling-off period for digital loans of tenor up to one year?"):
        r = retriever.retrieve(q, 20)
        assert r.version.mode == "current"
        assert all(h.payload["status"] not in ("superseded", "withdrawn") for h in r.hits), q
    # also when the question asks about history, if the request says "current"
    r = retriever.retrieve("What was the CTR due date under the original 2022 KYC Master Direction?", 20,
                           version="current")
    assert not ({h.doc_id for h in r.hits} & OLD_KYC)
    # and the filter itself: no old point passes it
    vis = store.scroll_all(scope_filter(Principal.system_principal(), VersionSpec("current")))
    assert vis and all(p.payload["status"] not in ("superseded", "withdrawn") for p in vis)


def test_as_of_date_before_the_replacement_brings_the_old_circular_back():
    before = retriever.retrieve(CTR_Q, 10, as_of="2024-01-01")
    docs = {h.doc_id for h in before.hits}
    assert "SYNDOC-004" in docs and "SYNDOC-095" not in docs  # 095 was issued later
    assert all(h.status in ("in_force", "current") for h in before.hits if h.doc_id in OLD_KYC)
    for d in ("2025-08-23", "2026-01-01"):  # on and after the replacement's date
        after = retriever.retrieve(CTR_Q, 10, as_of=d)
        assert not ({h.doc_id for h in after.hits} & OLD_KYC), d
        assert "SYNDOC-095" in {h.doc_id for h in after.hits}


def test_naming_a_superseded_circular():
    q = "What does RBI/2022-23/SYN-043 say about the cooling-off period?"
    strict = rag.answer(q, version="current")
    assert strict["retrieval"]["reason"] == "superseded_reference"
    assert "superseded by RBI/2025-26/SYN-041 on 2025-09-02" in strict["answer"]
    auto = rag.answer(q)
    assert auto["retrieval"]["version"]["source"] == "named_document"
    assert auto["citations"][0]["doc_id"] == "SYNDOC-018" and auto["citations"][0]["status"] == "superseded"


# ---------------------------------------------------------------- hashing and file revisions

_DRIVER = r"""
import json, sys
from app.ingestion.ingest import ingest
from app import store
out = ingest()
out.pop("hnsw", None)
pts = store.scroll_all()
out["points"] = [{k: p.payload[k] for k in ("doc_id", "tenant_id", "revision", "is_latest", "status",
                                           "valid_to_day", "text", "chunk_sha256")} for p in pts]
store.close()
print("@@" + json.dumps(out, default=str))
"""


def _run_ingest(env):
    p = subprocess.run([sys.executable, "-c", _DRIVER], cwd=APP, env=env, capture_output=True, text=True,
                       timeout=600)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.split("@@", 1)[1])


def test_reingest_skips_unchanged_files_and_versions_changed_ones(tmp_path):
    sys.path.insert(0, str(APP / "scripts"))
    import make_tenant_docs as mk
    rbi = tmp_path / "rbi" / "docs"
    rbi.mkdir(parents=True)
    cat = json.loads(settings.catalog_path.read_text(encoding="utf-8"))
    keep = [d for d in cat["documents"] if d["doc_id"] in ("SYNDOC-019", "SYNDOC-024")]
    for d in keep:
        shutil.copy(settings.docs_dir.parent / d["file"], rbi / Path(d["file"]).name)
    (rbi / "catalog.json").write_text(json.dumps({**cat, "documents": keep}), encoding="utf-8")
    tdir = tmp_path / "tenant"
    lines = mk.kyc_text("Tarangini Bank Ltd", "TRNG", mk.VALUES["TRNG"], 2026)
    mk.write_pdf(tdir / "TRNG" / "POL.pdf", lines)
    shutil.copy(tdir / "TRNG" / "POL.pdf", tdir / "TRNG" / "COPY.pdf")  # same bytes, other doc id
    rec = lambda doc_id, f: mk.record(doc_id, "TRNG", "1", "SCB", f"Policy {doc_id}", f"TRNG/{doc_id}", "KYC",
                                      "Know Your Customer (KYC) and Anti-Money Laundering", "general", 2,
                                      mk.KYC_ROLES, "2026-04-01", "in_force", [], None, f)
    tcat = {"documents": [rec("TRNG-A-POL", "TRNG/POL.pdf"), rec("TRNG-B-COPY", "TRNG/COPY.pdf")]}
    (tdir / "catalog.json").write_text(json.dumps(tcat), encoding="utf-8")
    env = {**os.environ, "DATA_DIR": str(tmp_path / "data"), "DOCS_DIR": str(rbi),
           "CATALOG_PATH": str(rbi / "catalog.json"), "TENANT_DOCS_DIR": str(tdir),
           "TENANT_CATALOG_PATH": str(tdir / "catalog.json"), "EMBED_BACKEND": "hash", "RERANKER": "lexical",
           "RAG_TRACE_FILE": str(tmp_path / "traces.jsonl"), "QDRANT_URL": ""}

    # 1. first run: full build; the copy is caught as a duplicate
    r1 = _run_ingest(env)
    assert r1["run"]["mode"] == "full" and r1["run"]["new"] == 3
    assert r1["run"]["duplicates"] == [{"doc": "1/TRNG-B-COPY", "same_as": "1/TRNG-A-POL"}]
    n1 = len(r1["points"])

    # 2. nothing changed: every file is skipped by hash, nothing embedded
    r2 = _run_ingest(env)
    assert r2["run"]["mode"] == "incremental" and r2["run"]["skipped"] == 3
    assert r2["run"]["chunks_embedded"] == 0 and len(r2["points"]) == n1

    # 3. the private policy changes: new revision, old points kept but not latest
    mk.write_pdf(tdir / "TRNG" / "POL.pdf", [l.replace("Rs 5 lakh", "Rs 9 lakh") for l in lines])
    # and the catalog marks the 2023 FAQ as replaced (file unchanged): payload updated in place
    keep[1].update(status_as_of_2026_12_27="withdrawn", superseded_by="SYNDOC-019")
    (rbi / "catalog.json").write_text(json.dumps({**cat, "documents": keep}), encoding="utf-8")
    r3 = _run_ingest(env)
    run = r3["run"]
    assert run["changed"] == 1 and run["docs"]["1/TRNG-A-POL"] == "revision 2"
    assert run["meta_updated"] == 1 and run["docs"]["shared/SYNDOC-024"] == "meta_updated"
    assert run["skipped"] == 1 and run["docs"]["shared/SYNDOC-019"] == "unchanged"
    # the copy no longer duplicates a current file, so now it is indexed in its own right
    assert run["docs"]["1/TRNG-B-COPY"] == "new"
    pol = [p for p in r3["points"] if p["doc_id"] == "TRNG-A-POL"]
    latest = [p for p in pol if p["is_latest"]]
    assert {p["revision"] for p in pol} == {1, 2} and {p["revision"] for p in latest} == {2}
    assert all("Rs 9 lakh" in p["text"] for p in latest)
    assert all("Rs 5 lakh" in p["text"] for p in pol if not p["is_latest"])
    faq = [p for p in r3["points"] if p["doc_id"] == "SYNDOC-024"]
    assert faq and all(p["status"] == "withdrawn" for p in faq)
    reg = json.loads((tmp_path / "data" / "doc_registry.json").read_text(encoding="utf-8"))["docs"]["1/TRNG-A-POL"]
    assert [r["revision"] for r in reg["revisions"]] == [1, 2] and reg["latest_revision"] == 2
    assert reg["revisions"][0]["file_sha256"] != reg["revisions"][1]["file_sha256"]


# ---------------------------------------------------------------- API: login, JWT, audit, traces

@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from app.api.main import app
    return TestClient(app)


def _login(client, username, password="Demo@2026"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]


def test_passwords_are_stored_as_bcrypt_hashes():
    auth._accounts()
    rows = json.loads(settings.auth_users_path.read_text(encoding="utf-8"))["users"]
    assert rows and all(r["password_hash"].startswith("$2") for r in rows)
    assert settings.demo_password not in settings.auth_users_path.read_text(encoding="utf-8")


def test_login_and_token_checks(client):
    assert client.post("/api/auth/login", json={"username": "trnge1000", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "nobody", "password": "x"}).status_code == 401
    assert client.post("/api/ask", json={"question": "cooling-off period?"}).status_code == 401
    h, user = _login(client, "trnge1000")
    assert (user["tenant_code"], user["role"]) == ("TRNG", "COMPLIANCE_OFFICER")
    me = client.get("/api/me", headers=h).json()
    assert me["tenant_id"] == "1" and me["role"] == "COMPLIANCE_OFFICER"
    tok = h["Authorization"].split()[1]
    head, body, sig = tok.split(".")
    bad = {"Authorization": f"Bearer {head}.{body}.{sig[:-2] + ('A' if sig[-2] != 'A' else 'B') + sig[-1]}"}
    assert client.get("/api/me", headers=bad).status_code == 401
    # a token whose claims were edited (tenant 1 -> 2) fails the signature check
    import base64
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    forged = base64.urlsafe_b64encode(json.dumps({**claims, "tenant_id": "2"}).encode()).decode().rstrip("=")
    assert client.get("/api/me", headers={"Authorization": f"Bearer {head}.{forged}.{sig}"}).status_code == 401
    expired, _ = auth.issue_token(auth.authenticate("trnge1000", "Demo@2026"), ttl_min=-1)
    r = client.get("/api/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_api_isolation_audit_and_traces(client):
    h2, _ = _login(client, "vdkse1000")  # VDKS compliance officer
    a = client.post("/api/ask", json={"question": CASH_Q}, headers=h2).json()
    assert a["user"]["tenant_code"] == "VDKS"
    assert {r["tenant_id"] for r in a["retrieved"]} <= {"shared", "2"}
    assert "Operation Krishna" in json.dumps(a) and "Operation Godavari" not in json.dumps(a)
    # the audit log has who, tenant and which documents came back
    entry = [e for e in map(json.loads, settings.audit_log_path.read_text(encoding="utf-8").splitlines())
             if e.get("trace_id") == a["trace_id"]][0]
    assert entry["action"] == "query" and entry["tenant_id"] == "2" and entry["role"] == "COMPLIANCE_OFFICER"
    assert entry["returned_doc_ids"][0] == "VDKS-POL-KYC-2026" and entry["question_sha256"]
    # every span of the trace carries the tenant and the role
    spans = [r for r in client.get(f"/api/trace/{a['trace_id']}", headers=h2).json()["records"]
             if r["type"] == "span"]
    assert len(spans) >= 8 and all(s["tenant_id"] == "2" and s["role"] == "COMPLIANCE_OFFICER" for s in spans)
    # another tenant can't open it; the auditor of tenant 1 sees only tenant 1's audit entries
    h1, _ = _login(client, "trnge1002")  # TRNG auditor
    assert client.get(f"/api/trace/{a['trace_id']}", headers=h1).status_code == 404
    log = client.get("/api/audit", headers=h1).json()
    assert log["entries"] and all(e["tenant_id"] == "1" for e in log["entries"])
    hb, _ = _login(client, "trnge1003")  # TRNG branch ops
    assert client.get("/api/audit", headers=hb).status_code == 403


def test_api_versions(client):
    h, _ = _login(client, "trnge1000")
    a = client.post("/api/ask", json={"question": CTR_Q, "as_of": "2024-01-01"}, headers=h).json()
    assert a["retrieval"]["version"] == {"mode": "as_of", "as_of": "2024-01-01", "source": "request"}
    assert "SYNDOC-095" not in {r["doc_id"] for r in a["retrieved"]}
    b = client.post("/api/ask", json={"question": CTR_Q}, headers=h).json()
    assert not ({r["doc_id"] for r in b["retrieved"]} & OLD_KYC)
