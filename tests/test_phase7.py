"""Phase 7: the client dashboard's read APIs and pages.

Every test writes its traces to a temp trace file (RAG_TRACE_FILE) and indexes only that file, so the
numbers are exact. What is checked: role gating per tab, tenant isolation of every read (no bank sees
another bank's traces, users, documents or numbers), the trace index (incremental reads, statuses),
the stage tree, the source preview's access check, and the pages themselves.
"""
from __future__ import annotations
import json, time

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.dashboard import admin, stats, traceindex
from app.security import auth
from app.security.directory import directory
from app.security.principal import Principal

Q = "What is the cap on Default Loss Guarantee cover for digital lending?"


@pytest.fixture()
def tracefile(tmp_path, monkeypatch):
    p = tmp_path / "traces.jsonl"
    monkeypatch.setenv("RAG_TRACE_FILE", str(p))
    traceindex.index().reset()
    yield p
    traceindex.index().reset()


@pytest.fixture(scope="module")
def client():
    from app.api.main import app
    return TestClient(app)


def demo(tenant: str, role: str) -> str:
    return next(a["username"] for a in auth.demo_logins() if a["tenant_id"] == tenant and a["role"] == role)


def login(client, tenant, role):
    r = client.post("/api/auth/login", json={"username": demo(tenant, role), "password": settings.demo_password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def P(tenant: str, role: str) -> Principal:
    u = next(u for u in sorted(directory().users.values(), key=lambda u: u.user_id)
             if u.tenant_id == tenant and u.role == role and u.is_active)
    return Principal.for_user(u)


def ask(client, h, q=Q):
    r = client.post("/api/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["trace_id"]


# ================================================================ pages

def test_dashboard_page_scripts_and_classic_page(client):
    r = client.get("/")
    assert r.status_code == 200 and 'src="/static/dashboard.js"' in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "<script>" not in r.text  # no inline script: the CSP can stay strict
    js = client.get("/static/dashboard.js")
    assert js.status_code == 200 and "/api/dashboard/tabs" in js.text
    assert "http://" not in js.text and "https://" not in js.text   # no CDN or outside calls
    assert client.get("/static/dashboard.css").status_code == 200
    assert client.get("/classic").status_code == 200


def test_dashboard_apis_need_a_login(client):
    for path in ["/api/dashboard/tabs", "/api/dashboard/overview", "/api/dashboard/traces", "/api/admin/users",
                 "/api/documents/SYNDOC-001"]:
        assert client.get(path).status_code == 401, path


# ================================================================ role gating

def test_tabs_follow_the_role(client):
    co = client.get("/api/dashboard/tabs", headers=login(client, "1", "COMPLIANCE_OFFICER")).json()
    assert co["tabs"] == ["chat", "overview", "evaluation", "quality", "retrieval", "models", "reliability", "traces", "admin"]
    assert co["traces_scope"] == "tenant" and "audit" in co["admin_sections"]
    bo = client.get("/api/dashboard/tabs", headers=login(client, "1", "BRANCH_OPS")).json()
    assert bo["tabs"] == ["chat", "traces"] and bo["traces_scope"] == "own" and bo["admin_sections"] == []
    sa = client.get("/api/dashboard/tabs", headers=login(client, "1", "SUPER_ADMIN")).json()
    assert "admin" in sa["tabs"] and "audit" not in sa["admin_sections"]   # audit stays with AUDITOR/COMPLIANCE
    assert sa["documents_readable"] is False                                # SUPER_ADMIN reads no documents


def test_ops_and_admin_tabs_refused_to_other_roles_and_audited(client, tracefile):
    h = login(client, "1", "BRANCH_OPS")
    for path in ["/api/dashboard/overview", "/api/dashboard/quality", "/api/dashboard/retrieval",
                 "/api/dashboard/models", "/api/dashboard/reliability", "/api/admin/users", "/api/admin/roles",
                 "/api/admin/acl", "/api/admin/documents"]:
        assert client.get(path, headers=h).status_code == 403, path
    last = [json.loads(x) for x in settings.audit_log_path.read_text(encoding="utf-8").splitlines()[-9:]]
    assert all(e["action"] == "access_denied" and e["role"] == "BRANCH_OPS" for e in last)
    assert {e["resource"] for e in last} >= {"dashboard/overview", "admin/users"}


def test_roles_are_settings(client, monkeypatch):
    import dataclasses
    from app.api import deps
    monkeypatch.setattr(deps, "settings", dataclasses.replace(settings, dashboard_roles="BRANCH_OPS", admin_roles=""))
    h = login(client, "1", "BRANCH_OPS")
    tabs = client.get("/api/dashboard/tabs", headers=h).json()["tabs"]
    assert "overview" in tabs and "admin" not in tabs
    assert client.get("/api/dashboard/overview", headers=h).status_code == 200
    assert client.get("/api/admin/users", headers=login(client, "1", "COMPLIANCE_OFFICER")).status_code == 403


# ================================================================ tenant isolation

def test_numbers_and_traces_are_per_bank(client, tracefile):
    h1, h2 = login(client, "1", "COMPLIANCE_OFFICER"), login(client, "2", "COMPLIANCE_OFFICER")
    t1 = {ask(client, h1), ask(client, h1)}
    t2 = {ask(client, h2)}
    o1 = client.get("/api/dashboard/overview?days=1", headers=h1).json()
    o2 = client.get("/api/dashboard/overview?days=1", headers=h2).json()
    assert o1["tenant_id"] == "1" and o1["kpis"]["queries"] == 2
    assert o2["tenant_id"] == "2" and o2["kpis"]["queries"] == 1
    l1 = {t["trace_id"] for t in client.get("/api/dashboard/traces", headers=h1).json()["traces"]}
    l2 = {t["trace_id"] for t in client.get("/api/dashboard/traces", headers=h2).json()["traces"]}
    assert t1 <= l1 and not (l1 & t2) and t2 <= l2 and not (l2 & t1)
    # opening another bank's trace: 404, same as one that doesn't exist
    other = next(iter(t1))
    assert client.get(f"/api/dashboard/traces/{other}", headers=h2).status_code == 404
    assert client.get("/api/dashboard/traces/ffffffffffffffff", headers=h2).status_code == 404
    assert client.get(f"/api/dashboard/traces/{other}", headers=h1).status_code == 200
    # every tab's payload names only the caller's bank
    for tab in ["retrieval", "models", "reliability", "quality"]:
        body = client.get(f"/api/dashboard/{tab}?days=1", headers=h2).json()
        assert body["tenant_id"] == "2"
        assert not any(t in json.dumps(body) for t in t1), tab


def test_tenant_query_params_cannot_widen_the_scope(client, tracefile):
    h1, h2 = login(client, "1", "COMPLIANCE_OFFICER"), login(client, "2", "COMPLIANCE_OFFICER")
    t1 = ask(client, h1)
    for path in [f"/api/dashboard/traces?tenant_id=1&q={t1}", "/api/dashboard/overview?tenant_id=1&days=1"]:
        body = client.get(path, headers=h2).json()
        assert body["tenant_id"] == "2" and t1 not in json.dumps(body)


def test_staff_see_only_their_own_traces(client, tracefile):
    co, bo = login(client, "1", "COMPLIANCE_OFFICER"), login(client, "1", "BRANCH_OPS")
    mine = ask(client, bo, "What is the cooling-off period for digital loans up to one year?")
    theirs = ask(client, co)
    rows = client.get("/api/dashboard/traces", headers=bo).json()
    ids = {t["trace_id"] for t in rows["traces"]}
    assert rows["scope"] == "own" and mine in ids and theirs not in ids
    assert client.get(f"/api/dashboard/traces/{theirs}", headers=bo).status_code == 404
    all_ = {t["trace_id"] for t in client.get("/api/dashboard/traces", headers=co).json()["traces"]}
    assert {mine, theirs} <= all_                       # the compliance officer sees the bank's
    only = {t["trace_id"] for t in client.get("/api/dashboard/traces?mine=true", headers=co).json()["traces"]}
    assert theirs in only and mine not in only


def test_admin_lists_only_own_bank(client):
    h = login(client, "2", "COMPLIANCE_OFFICER")
    users = client.get("/api/admin/users", headers=h).json()
    tenant2 = {u.user_id for u in directory().users.values() if u.tenant_id == "2"}
    assert users["tenant_id"] == "2" and {u["user_id"] for u in users["users"]} == tenant2
    assert all("***@" in u["email"] for u in users["users"])        # emails masked
    acl = client.get("/api/admin/acl", headers=h).json()
    assert acl["matrix"]["COMPLIANCE_OFFICER"] == sorted(directory().readable_topics("2", "COMPLIANCE_OFFICER"))
    docs = client.get("/api/admin/documents", headers=h).json()["documents"]
    ids = {d["doc_id"] for d in docs}
    assert "VDKS-POL-KYC-2026" in ids and not any(i.startswith(("TRNG-", "ARND-", "PGST-", "KSTJ-", "NLPL-")) for i in ids)
    assert any(d["status"] == "superseded" and d["superseded_by_ref"] for d in docs)   # versions shown


def test_source_preview_checks_tenant_and_role(client):
    co1, co2, bo1 = (login(client, "1", "COMPLIANCE_OFFICER"), login(client, "2", "COMPLIANCE_OFFICER"),
                     login(client, "1", "BRANCH_OPS"))
    r = client.get("/api/documents/TRNG-POL-KYC-2025", headers=co1)
    assert r.status_code == 200 and r.json()["private"] and r.json()["newer_versions"]
    assert client.get("/api/documents/TRNG-POL-KYC-2025", headers=co2).status_code == 404    # another bank's
    assert client.get("/api/documents/TRNG-PB-FRM-2026", headers=bo1).status_code == 404     # restricted, not her role
    d = client.get("/api/documents/SYNDOC-001", headers=co1).json()
    assert d["status"] == "superseded" and d["newer_versions"][0]["ref_no"] == "RBI/2024-25/SYN-058"
    assert client.get("/api/documents/NOPE-1", headers=co1).status_code == 404


def test_admin_documents_say_what_the_caller_may_read():
    rows = {d["doc_id"]: d for d in admin.documents(P("1", "BRANCH_OPS"))["documents"]}
    assert rows["TRNG-PB-FRM-2026"]["readable_by_you"] is False      # restricted FRM playbook
    assert rows["TRNG-POL-KYC-2026"]["readable_by_you"] is True
    assert not any(d.startswith("VDKS-") for d in rows)


# ================================================================ trace index and statistics

def _w(p, *recs):
    with open(p, "a", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")


def _trace(tid, tenant="1", kind="agent", user="1", start=None):
    return {"trace_id": tid, "type": "trace", "tenant_id": tenant, "user_id": user, "role": "COMPLIANCE_OFFICER",
            "kind": kind, "start": start or time.time()}


def _span(tid, stage, status="ok", parent=None, ms=10.0, sid=None, **meta):
    return {"trace_id": tid, "type": "span", "span_id": sid or f"{stage[:6]}{tid[-2:]}", "parent_id": parent,
            "stage": stage, "status": status, "latency_ms": ms, "start": time.time(), "input": "q?",
            "error": "TimeoutError: read timed out" if status == "error" else None, "meta": meta}


def test_trace_index_reads_incrementally_and_sets_statuses(tracefile):
    _w(tracefile, _trace("aa01"), _span("aa01", "agent", ms=120, sid="r1", knows=True))
    ix = traceindex.index()
    assert ix.refresh() == 2 and ix.get("aa01")["status"] == "ok"
    # a failure inside a request that still answered: degraded; a failed root: error
    _w(tracefile, _trace("aa02"), _span("aa02", "dep.groq.failed", "error", parent="r2"),
       _span("aa02", "llm.fallback", "fallback", parent="r2", **{"from": "groq", "to": "gemini"}),
       _span("aa02", "agent", ms=900, sid="r2", knows=True),
       _trace("aa03", kind="ask"), _span("aa03", "request", "error", ms=40, sid="r3"))
    assert ix.refresh() == 6
    s2, s3 = ix.get("aa02"), ix.get("aa03")
    assert s2["status"] == "degraded" and s2["timeouts"] == 1 and s2["fallbacks"][0]["to"] == "gemini"
    assert s3["status"] == "error" and s3["first_error"]["stage"] == "request"
    # a half-written line is read next time, not lost
    with open(tracefile, "a", encoding="utf-8") as f:
        f.write(json.dumps(_trace("aa04"))[:-5])
    assert ix.refresh() == 0
    with open(tracefile, "a", encoding="utf-8") as f:
        f.write(json.dumps(_trace("aa04"))[-5:] + "\n")
    assert ix.refresh() == 1 and ix.get("aa04") is not None
    # a replaced (shorter) file starts over
    tracefile.write_text(json.dumps(_trace("bb01")) + "\n", encoding="utf-8")
    ix.refresh()
    assert ix.get("aa01") is None and ix.get("bb01") is not None


def test_stats_from_known_traces(tracefile):
    _w(tracefile,
       _trace("cc01"), _span("cc01", "cache.answer", parent="x1", hit=False),
       _span("cc01", "agent.documents.rewrite", parent="x1"),
       _span("cc01", "llm.groq", parent="x1", model="m1", tokens_in=100, tokens_out=20),
       _span("cc01", "agent", ms=100, sid="x1", knows=True, attempts=2),
       _trace("cc02"), _span("cc02", "cache.answer", parent="x2", hit=True),
       _span("cc02", "agent", ms=300, sid="x2", knows=True, cache_hit=True),
       _trace("cc03"), _span("cc03", "breaker.qdrant", parent="x3", **{"from": "closed", "to": "open"}),
       _span("cc03", "breaker.qdrant.rejected", "skipped", parent="x3"),
       _span("cc03", "agent", ms=500, sid="x3", knows=False),
       _trace("cc09", tenant="2"), _span("cc09", "agent", "error", ms=9000, sid="x9"))
    o = stats.overview("1", 1)
    assert o["kpis"]["queries"] == 3 and o["kpis"]["error_rate"] == 0 and o["kpis"]["p95_ms"] == 500.0
    r = stats.retrieval("1", 1)
    assert r["kpis"]["cache_hit_rate"] == 0.5 and r["kpis"]["crag_retry_rate"] == 0.5
    assert r["kpis"]["no_answer_rate"] == 0.3333
    m = stats.models("1", 1)
    assert m["models"][0]["provider"] == "groq" and m["models"][0]["tokens_in"] == 100
    rel = stats.reliability("1", 1)
    assert rel["kpis"]["breaker_trips"] == 1 and rel["kpis"]["breaker_rejections"] == 1
    assert stats.overview("2", 1)["kpis"]["error_rate"] == 1.0


def test_percentile_is_nearest_rank():
    assert stats.pct([], 95) is None
    assert stats.pct([10, 20, 30, 40], 50) == 20 and stats.pct(list(range(1, 101)), 95) == 95


def test_trace_tree_nests_spans_and_keeps_errors(client, tracefile):
    _w(tracefile, _trace("dd01", user="1"), _span("dd01", "retrieval.dense", "error", parent="p1", sid="c1"),
       _span("dd01", "agent.documents.retrieve", "fallback", parent="r1", sid="p1"),
       _span("dd01", "agent", sid="r1"))
    tree = stats.trace_tree([json.loads(x) for x in tracefile.read_text(encoding="utf-8").splitlines()])
    assert tree[0]["stage"] == "agent" and tree[0]["children"][0]["children"][0]["stage"] == "retrieval.dense"
    assert tree[0]["children"][0]["children"][0]["error"].startswith("TimeoutError")
    h = login(client, "1", "COMPLIANCE_OFFICER")
    r = client.get("/api/dashboard/traces/dd01", headers=h).json()
    assert r["summary"]["status"] == "degraded" and r["tree"][0]["depth"] == 0
    listed = client.get("/api/dashboard/traces?q=retrieval.dense", headers=h).json()["traces"]
    assert [t["trace_id"] for t in listed] == ["dd01"]


def test_trace_list_filters(client, tracefile):
    _w(tracefile, _trace("ee01"), _span("ee01", "agent", ms=50, sid="r"),
       _trace("ee02", kind="ask"), _span("ee02", "request", "error", ms=4000, sid="s"))
    h = login(client, "1", "AUDITOR")
    get = lambda q: [t["trace_id"] for t in client.get("/api/dashboard/traces?" + q, headers=h).json()["traces"]]  # noqa: E731
    assert get("status=error") == ["ee02"] and get("kind=agent") == ["ee01"]
    assert get("min_ms=1000") == ["ee02"]
    body = client.get("/api/dashboard/traces", headers=h).json()
    assert body["counts"]["error"] == 1 and body["counts"]["ok"] == 1
    assert client.get("/api/dashboard/traces?status=bogus", headers=h).status_code == 422


def test_audit_log_action_filter(client):
    h = login(client, "1", "AUDITOR")
    e = client.get("/api/audit?action=login&limit=5", headers=h).json()["entries"]
    assert e and all(x["action"] == "login" and x["tenant_id"] == "1" for x in e)


def test_quality_tab_reads_saved_eval_runs(client, tmp_path, monkeypatch):
    import dataclasses
    from app.dashboard import stats as st
    run = {"set": "holdout30", "judge": "offline", "ts": time.time(), "endpoint": "agent",
           "summary": {"answer_correctness": 0.75, "faithfulness": 0.9}, "comparison": {"ok": True, "failures": []}}
    (tmp_path / "latest-holdout30-offline.json").write_text(json.dumps(run), encoding="utf-8")
    (tmp_path / "answers-holdout30-offline-20261227T000000Z.json").write_text(json.dumps(run), encoding="utf-8")
    monkeypatch.setattr(st, "settings", dataclasses.replace(settings, eval_runs_dir=tmp_path))
    q = client.get("/api/dashboard/quality", headers=login(client, "1", "COMPLIANCE_OFFICER")).json()
    assert q["eval"]["latest"][0]["summary"]["answer_correctness"] == 0.75 and q["eval"]["latest"][0]["gate"]["ok"]
    assert len(q["eval"]["history"]) == 1 and "summary" in q["feedback"]
