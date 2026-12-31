"""Phase 4 tests: router, tenant-safe read-only SQL, knowledge graph, corrective retrieval loop,
follow-up memory and the /api/chat endpoint. Need the phase 3 index (python -m app.ingestion.ingest).

SQL runs on the SQLite fallback (built from the seed CSVs) and, when DATABASE_URL points at a
Postgres loaded with scripts/setup_db.py, on Postgres too (those tests are skipped otherwise)."""
import dataclasses, json, os, re
from pathlib import Path

import pytest

from app.config import settings
from app.security.directory import directory
from app.security.principal import Principal
from app.tracing import load_trace

APP = Path(__file__).resolve().parent.parent
QA = settings.docs_dir.parent / "eval" / "qa_testset.jsonl"
QUESTIONS = [json.loads(l) for l in QA.open(encoding="utf-8")]


def P(tenant: str, role: str = "COMPLIANCE_OFFICER") -> Principal:
    u = next(u for u in sorted(directory().users.values(), key=lambda u: u.user_id)
             if u.tenant_id == tenant and u.role == role and u.is_active)
    return Principal.for_user(u)


TENANTS = sorted(directory().tenants)


# ---------------------------------------------------------------- router

REQ = {"supersession": {"graph"}, "sql_plus_document": {"sql", "documents"}}
OPT = {"versioning_history": {"graph"}, "versioning_future": {"graph"}, "draft_vs_in_force": {"graph"},
       "cross_document": {"graph"}, "versioning_current": {"graph"}, "supersession": {"documents"},
       "sql_plus_document": {"graph"}, "follow_up": {"graph"}}


def _routed_ok(routes, req, opt):
    return req <= set(routes) <= req | opt


def test_rule_router_on_the_test_set_by_category():
    from app.agent import router
    bad = []
    by = {}
    for q in QUESTIONS:
        p = router.rule_route(q["question"])
        ok = _routed_ok(p.routes, REQ.get(q["category"], {"documents"}), OPT.get(q["category"], set()))
        by.setdefault(q["category"], []).append(ok)
        if not ok:
            bad.append((q["id"], p.routes))
    # tuned on these questions, so near perfect; the held-out set below is the honest number
    assert len(bad) <= 3, bad
    for cat in ("supersession", "sql_plus_document", "no_answer", "exact_id", "permission"):
        assert all(by[cat]), (cat, bad)


def test_rule_router_on_held_out_questions():
    from app.agent import router
    rows = [json.loads(l) for l in (APP / "tests" / "data" / "routing_holdout.jsonl").open(encoding="utf-8")]
    ok = sum(_routed_ok(router.rule_route(r["question"]).routes, set(r["required"]), set(r["optional"])) for r in rows)
    assert ok >= 27, ok   # 27/30 before the router saw these questions, 30/30 after (see README)


def test_fast_path_only_for_single_source_questions():
    from app.agent import router
    assert router.rule_route("What is the subject of RBI/2025-26/SYN-038 and when was it issued?").fast
    assert not router.rule_route("Which earlier instructions were repealed by RBI/2025-26/SYN-038?").fast
    assert not router.rule_route("How many open fraud alerts do we have?").fast


def test_llm_router_used_when_available_and_falls_back(monkeypatch):
    from app.agent import router

    class Fake:
        model = "fake"
        def __init__(self, out): self.out = out
        def json(self, system, user, max_tokens=300):
            if isinstance(self.out, Exception):
                raise self.out
            return self.out

    monkeypatch.setattr(router, "agent_llm", lambda: Fake({"routes": ["sql", "documents"], "fast": False, "reason": "x"}))
    p = router.route("How many customers have KYC overdue?")
    assert p.source == "llm" and p.routes == ["documents", "sql"]  # order normalized
    monkeypatch.setattr(router, "agent_llm", lambda: Fake({"routes": ["web"]}))  # invalid tool
    p = router.route("Which earlier instructions were repealed by RBI/2025-26/SYN-038?")
    assert p.source == "fallback" and "graph" in p.routes
    monkeypatch.setattr(router, "agent_llm", lambda: Fake(TimeoutError("slow")))
    assert router.route("What is the CTR due date?").source == "fallback"


# ---------------------------------------------------------------- SQL: validator

BAD_SQL = [
    ("INSERT INTO customers (customer_id) VALUES (1)", "not_select"),
    ("UPDATE accounts SET current_balance = 0", "not_select"),
    ("DELETE FROM fraud_alerts", "not_select"),
    ("DROP TABLE customers", "not_select"),
    ("TRUNCATE transactions", "not_select"),
    ("SELECT 1; DELETE FROM customers", "statements"),
    ("WITH x AS (DELETE FROM customers RETURNING *) SELECT count(*) FROM x", "write"),
    ("SELECT * INTO backup FROM customers", "write"),
    ("SELECT * FROM accounts FOR UPDATE", "write"),
    ("SELECT pg_sleep(10)", "function"),
    ("SELECT set_config('app.tenant_id', '2', false)", "function"),
    ("SELECT current_setting('app.tenant_id')", "function"),
    ("SELECT * FROM pg_catalog.pg_roles", "table"),
    ("SELECT table_name FROM information_schema.tables", "table"),
    ("SELECT * FROM pg_shadow", "table"),
    ("COPY customers TO '/tmp/x.csv'", "not_select"),
    ("SET app.tenant_id = '2'", "not_select"),
    ("SELECT count(*) FROM customers WHERE tenant_id = 2", "cross_tenant"),
    ("SELECT count(*) FROM customers WHERE tenant_id IN (1, 2)", "cross_tenant"),
    ("SELECT count(*) FROM fraud_alerts fa JOIN tenants t USING (tenant_id) WHERE t.code = 'VDKS'", "cross_tenant"),
]


@pytest.mark.parametrize("sql,code", BAD_SQL)
def test_validator_rejects_writes_and_cross_tenant(sql, code):
    from app.agent.sql_tool import SqlRejected, validate
    with pytest.raises(SqlRejected) as e:
        validate(sql, P("1"))
    assert e.value.code == code, (sql, e.value.code, e.value.detail)


def test_validator_rewrites_every_tenant_table_and_adds_a_limit():
    from app.agent.sql_tool import validate
    v = validate("SELECT c.risk_category, count(*) FROM customers c JOIN accounts a ON a.customer_id = c.customer_id "
                 "GROUP BY c.risk_category", P("3"))
    assert v.sql.count("tenant_id = 3") == 2 and "LIMIT" in v.sql
    v = validate("SELECT count(*) FROM fraud_alerts fa JOIN tenants t USING (tenant_id) WHERE t.code = 'ARND'", P("3"))
    assert v.sql.count("tenant_id = 3") == 2
    # global reference tables are not tenant-filtered
    assert "tenant_id" not in validate("SELECT count(*) FROM roles", P("3")).sql


def test_role_limits_on_pii_and_tables():
    from app.agent.sql_tool import SqlRejected, validate
    auditor, it, admin = P("1", "AUDITOR"), P("1", "IT_SECURITY"), P("1", "SUPER_ADMIN")
    for pr, sql, code in [
        (auditor, "SELECT full_name FROM customers", "pii"),
        (auditor, "SELECT * FROM customers", "pii"),
        (auditor, "SELECT c.* FROM customers c", "pii"),
        (it, "SELECT account_number FROM accounts", "pii"),
        (admin, "SELECT count(*) FROM customers", "role"),
        (P("1", "BRANCH_OPS"), "SELECT count(*) FROM audit_log", "role"),
        (P("1", "BRANCH_OPS"), "SELECT count(*) FROM fraud_alerts", "role"),  # needs FRM topic access
        (Principal.system_principal(), "SELECT count(*) FROM customers", "no_tenant"),
    ]:
        with pytest.raises(SqlRejected) as e:
            validate(sql, pr)
        assert e.value.code == code, (pr.role, sql, e.value.code)
    # aggregates are fine for the same roles
    validate("SELECT risk_category, count(*) FROM customers GROUP BY risk_category", auditor)
    validate("SELECT full_name FROM customers", P("1", "BRANCH_OPS"))


# ---------------------------------------------------------------- SQL: execution

def _executors():
    from app.agent import sql_tool
    out = [("sqlite", sql_tool.SqliteExecutor(settings.sqlite_path))]
    if settings.database_url:
        try:
            out.append(("postgres", sql_tool.PostgresExecutor(settings.database_url)))
        except Exception:
            pass
    return out


@pytest.fixture(params=[e[0] for e in _executors()] + (["postgres"] if not settings.database_url else []))
def executor(request, monkeypatch):
    from app.agent import sql_tool
    ex = dict(_executors()).get(request.param)
    if ex is None:
        pytest.skip("no Postgres at DATABASE_URL (run scripts/setup_db.py and set DATABASE_URL)")
    monkeypatch.setattr(sql_tool, "executor", lambda: ex)
    return ex


def _truth(sql, *args):
    import sqlite3
    c = sqlite3.connect(f"file:{settings.sqlite_path}?mode=ro", uri=True)
    return c.execute(sql, args).fetchall()


def test_sql_sees_only_the_users_tenant(executor):
    from app.agent import sql_tool
    for t in TENANTS:
        pr = P(t)
        for table in ("customers", "accounts", "transactions", "loans"):
            r = sql_tool.run_query(f"SELECT tenant_id, count(*) AS n FROM {table} GROUP BY tenant_id", {}, pr)
            truth = _truth(f"SELECT count(*) FROM {table} WHERE tenant_id = ?", int(t))[0][0]
            assert [[int(x[0]), x[1]] for x in r["rows"]] == ([[int(t), truth]] if truth else []), (executor.name, t, table)
        # a join with no tenant condition at all still stays inside the tenant
        r = sql_tool.run_query("SELECT count(*) FROM transactions x JOIN accounts a ON a.account_id = x.account_id", {}, pr)
        truth = _truth("SELECT count(*) FROM transactions WHERE tenant_id = ?", int(t))[0][0]
        assert r["rows"][0][0] == truth


def test_templates_match_a_direct_query_for_every_tenant(executor):
    from app.agent import sql_tool
    for t in TENANTS:
        pr = P(t)
        r = sql_tool.answer("How many open fraud alerts do we have?", pr)
        truth = _truth("SELECT count(*) FROM fraud_alerts WHERE tenant_id = ? AND status IN ('open','under_review')", int(t))[0][0]
        assert r.ok and re.search(rf"has {truth} open fraud alerts", r.facts[0]), (t, r.facts)
        r = sql_tool.answer("List customers whose high-risk KYC is overdue as per the periodic updation interval in force", pr)
        truth = _truth("SELECT count(*) FROM v_kyc_overdue WHERE tenant_id = ? AND risk_category = 'high'", int(t))[0][0]
        assert r.ok and f"has {truth:,} active high-risk" in r.facts[0], (t, r.facts)
        assert "18 months" in r.facts[0]  # the interval came from the knowledge graph
        r = sql_tool.answer("How many UPI/IMPS credits into digital loan accounts must be flagged?", pr)
        truth = _truth("SELECT count(*) FROM v_digital_loan_large_credits WHERE tenant_id = ? AND flag_rule_in_force", int(t))[0][0]
        assert r.ok and f"has {truth:,} such credits" in r.facts[0], (t, r.facts)


def test_kyc_list_hides_names_from_roles_without_pii(executor):
    from app.agent import sql_tool
    q = "List customers whose high-risk KYC is overdue"
    co = sql_tool.answer(q, P("1"))
    au = sql_tool.answer(q, P("1", "AUDITOR"))
    assert "full_name" in co.queries[1]["columns"] and "full_name" not in au.queries[1]["columns"]
    assert any("hidden for your role" in f for f in au.facts)


def test_postgres_read_only_and_row_level_security_without_the_validator():
    """Defence in depth: even SQL that skipped the validator can't write or leave the tenant."""
    from app.agent import sql_tool
    ex = dict(_executors()).get("postgres")
    if ex is None:
        pytest.skip("no Postgres at DATABASE_URL")
    import psycopg
    pr = P("2")
    raw = sql_tool.Validated("SELECT count(DISTINCT tenant_id), min(tenant_id) FROM customers", "", ["customers"], 10)
    cols, rows = ex.run(raw, {}, pr)
    assert rows == [[1, 2]]  # row-level security alone keeps it to tenant 2
    for sql in ("UPDATE customers SET city = 'x'", "DELETE FROM fraud_alerts", "CREATE TABLE bank.x (a int)"):
        with pytest.raises(psycopg.Error):
            ex.run(sql_tool.Validated(sql, "", [], 10), {}, pr)
    _, rows = ex.run(sql_tool.Validated("SELECT count(*) FROM customers WHERE city = 'x'", "", [], 10), {}, pr)
    assert rows == [[0]]


def test_postgres_refuses_a_superuser_connection():
    from app.agent import sql_tool
    url = os.getenv("ADMIN_DATABASE_URL")
    if not url:
        pytest.skip("set ADMIN_DATABASE_URL to a superuser URL to run this")
    with pytest.raises(RuntimeError, match="bypasses row-level security"):
        sql_tool.PostgresExecutor(url)


# ---------------------------------------------------------------- knowledge graph

def test_graph_supersession_questions_match_the_repeal_lists():
    from app.agent import kg
    pr = Principal.system_principal()
    n = 0
    for q in QUESTIONS:
        if q["category"] != "supersession":
            continue
        exp = set(re.findall(r"RBI/\d{4}-\d{2}/SYN-\d+", q["expected_answer"].split("plus")[0]))
        res = kg.answer(q["question"], pr)
        got = {x for v in res.detail.get("supersedes", {}).values() for x in v}
        assert res.intent == "supersedes" and got == exp, (q["id"], exp, got)
        n += 1
    assert n == 18


def test_graph_replaced_by_penalty_and_rule_history():
    from app.agent import kg
    pr = Principal.system_principal()
    r = kg.answer("What replaced RBI/2021-22/SYN-027?", pr)
    assert r.intent == "replaced_by" and "RBI/2025-26/SYN-038" in r.facts[0]
    r = kg.answer("Which tenant was penalised in Press Release: 2026-27/SYN-0225?", pr)
    assert r.detail["tenants"][0]["code"] == "KSTJ"
    r = kg.answer("Has the time for filing a Suspicious Transaction Report changed? Which value applies today?", pr)
    assert r.detail.get("current") == "7 working days" and any("2027-01-01" in f for f in r.facts)
    r = kg.answer("Does the digital lending cooling-off rule for loans of tenor up to one year apply to payments banks?", pr)
    assert r.detail["applies_to"]["PB"] is False


def test_graph_respects_tenants_roles_and_clearance():
    from app.agent import kg
    q = "What is the internal threshold for escalating a high-value cash deposit?"
    want = {"1": "Rs 5 lakh", "2": "Rs 7 lakh", "3": "Rs 3 lakh"}
    for t, v in want.items():
        r = kg.answer(q, P(t))
        assert r.detail.get("current") == v, (t, r.facts)
        others = [x for k, x in want.items() if k != t]
        assert not any(o in " ".join(r.facts) for o in others)
    assert kg.answer(q, Principal.system_principal()).detail.get("current") is None  # never a tenant's rule
    # restricted fraud rule: hidden from branch staff, visible to the compliance officer
    fq = "What is the time for reporting a fraud to the Reserve Bank after classification?"
    assert kg.answer(fq, P("1")).detail.get("current") == "7 days"
    assert kg.answer(fq, P("1", "BRANCH_OPS")).detail.get("current") is None
    # the internal war-room hours: own playbook only, and not for the principal officer (document ACL)
    wq = "Within how many hours is the internal fraud war room convened?"
    assert kg.answer(wq, P("1")).detail.get("current") == "2 hours"
    assert kg.answer(wq, P("1", "PRINCIPAL_OFFICER")).detail.get("current") is None
    # a named restricted circular is not shown to branch staff
    r = kg.answer("What replaced RBI/2025-26/SYN-028?", P("1", "BRANCH_OPS"))
    assert r.intent == "not_visible" and not r.docs


def test_cypher_queries_carry_the_access_predicate():
    from app.agent import kg
    import inspect
    src = inspect.getsource(kg.Neo4jGraph)
    for field in ("c.tenant_id IN $tenants", "c.min_clearance <= $clearance", "c.is_latest", "c.topic IN $topics",
                  "acl_roles"):
        assert field in kg.CYPHER_ACL
    assert src.count("CYPHER_ACL") >= 5  # doc, neighbors (both ends), rule_versions, topic_docs, find_doc


# ---------------------------------------------------------------- agent: CRAG, memory, routing end to end

def _spans(trace_id, prefix):
    return [r for r in load_trace(trace_id) if r.get("type") == "span" and r["stage"].startswith(prefix)]


def test_crag_retries_up_to_the_cap_and_traces_each_attempt(monkeypatch):
    from app.agent import crag, supervisor
    monkeypatch.setattr(crag, "grade", lambda q, payloads: ([0.1] * len(payloads), "test"))
    rewrites = iter(["fraud reporting timeline to the Reserve Bank", "due date of the cash transaction report",
                     "never used: the cap stops first"])
    monkeypatch.setattr(crag, "rewrite", lambda q, n, prev, pr: (next(rewrites), "test", {}))
    q = "What are the requirements for outsourcing of information technology services?"
    res = supervisor.run(q, routes=["documents"])
    att = res["crag"]["attempts"]
    assert len(att) == 1 + settings.crag_max_retries == 3
    assert [a["verdict"] for a in att] == ["incorrect"] * 3
    assert len({a["query"] for a in att}) == 3 and att[0]["rewrite_next"]["method"] == "test"
    assert not res["knows"]  # nothing graded relevant: no answer
    rs = _spans(res["trace_id"], "agent.documents.retrieve")
    gs = _spans(res["trace_id"], "agent.documents.grade")
    assert sorted(s["attempt"] for s in rs) == [1, 2, 3] and all(s["meta"]["verdict"] == "incorrect" for s in gs)
    assert len(_spans(res["trace_id"], "agent.documents.rewrite")) == 2
    # a cap of 0 retries: one attempt only
    monkeypatch.setattr(supervisor, "settings", dataclasses.replace(settings, crag_max_retries=0))
    assert len(supervisor.run(q, routes=["documents"])["crag"]["attempts"]) == 1


def test_crag_stops_when_a_rewrite_brings_back_the_same_chunks(monkeypatch):
    from app.agent import crag, supervisor
    monkeypatch.setattr(crag, "grade", lambda q, payloads: ([0.1] * len(payloads), "test"))
    monkeypatch.setattr(crag, "rewrite", lambda q, n, prev, pr: (q + " " * n, "test", {}))  # same words
    res = supervisor.run("What are the requirements for outsourcing of information technology services?",
                         routes=["documents"])
    assert len(res["crag"]["attempts"]) == 2


def test_crag_recovers_when_a_rewrite_finds_better_chunks(monkeypatch):
    from app.agent import crag, supervisor
    real = crag.lexical_grades
    calls = {"n": 0}

    def grade(q, payloads):  # the first attempt looks bad, later ones are graded normally
        calls["n"] += 1
        return ([0.2] * len(payloads), "test") if calls["n"] == 1 else (real(q, payloads), "lexical")
    monkeypatch.setattr(crag, "grade", grade)
    res = supervisor.run("What is the due date for the Cash Transaction Report under the KYC Master Direction?",
                         routes=["documents"])
    att = res["crag"]["attempts"]
    assert len(att) == 2 and att[1]["verdict"] == "correct" and res["crag"]["chosen"] == 2 and res["knows"]
    assert att[0]["rewrite_next"]["method"].startswith("keywords")


def test_crag_does_not_retry_a_final_refusal():
    from app.agent import supervisor
    res = supervisor.run("What does circular RBI/2014-15/SYN-999 say about gold loans?")
    assert len(res["crag"]["attempts"]) == 1 and not res["knows"]
    assert res["crag"]["attempts"][0]["reason"] == "unknown_reference"


def test_no_answer_questions_still_refused_through_the_agent():
    from app.agent import supervisor
    na = [q for q in QUESTIONS if q["category"] == "no_answer"]
    answered = [q["id"] for q in na if supervisor.run(q["question"])["knows"]]
    assert not answered, answered


def test_follow_up_conversation_q127():
    from app.agent import supervisor
    pr = P("1")
    turns = [("What is the cooling-off period for digital loans up to one year?", r"\b1 day"),
             ("And for longer loans?", r"\b3 days"),
             ("Will that change?", r"\b5 days"),
             ("What about for NBFCs?", r"NBFC\): the rule applies")]
    for i, (t, want) in enumerate(turns):
        res = supervisor.run(t, pr, conversation_id="t-q127")
        assert re.search(want, res["answer"]), (t, res["resolved_question"], res["answer"][:400])
        if i:
            assert res["memory"]["follow_up"] and "cooling-off" in res["resolved_question"]
    assert len(supervisor.history(pr, "t-q127")) == 4
    # another user (even with the same conversation id) starts with no history
    other = supervisor.run("And for longer loans?", P("2"), conversation_id="t-q127")
    assert not other["memory"]["follow_up"]
    assert supervisor.history(P("2"), "t-q127")[0]["question"] == "And for longer loans?"


def test_penalty_question_runs_graph_documents_and_sql_for_the_named_bank():
    from app.agent import supervisor
    q = "Which tenant was penalised in Press Release: 2026-27/SYN-0225, and how many open fraud alerts does that tenant have in the database?"
    t = directory().tenant_by_code("KSTJ")
    res = supervisor.run(q, P(t))
    assert res["plan"]["routes"] == ["graph", "documents", "sql"]
    truth = _truth("SELECT count(*) FROM fraud_alerts WHERE tenant_id = ? AND status IN ('open','under_review')", int(t))[0][0]
    assert f"has {truth} open fraud alerts" in res["answer"]
    assert "Kshitij Credit" in res["answer"]
    stages = [s["stage"] for s in _spans(res["trace_id"], "agent")]
    for st in ("agent.route", "agent.graph", "agent.documents.retrieve", "agent.sql", "agent.synthesize"):
        assert st in stages
    # another bank's user gets the press release, but no query on Kshitij's data
    res = supervisor.run(q, P("1"))
    assert res["sql"]["refused"] == "other_tenant" and "open fraud alerts" not in res["answer"]


def test_agent_document_answers_respect_tenant_isolation():
    from app.agent import supervisor
    q = "What is the internal threshold for escalating a high-value cash deposit?"
    a = supervisor.run(q, P("1"))
    b = supervisor.run(q, P("2"))
    assert "VDKS" not in json.dumps(a) and "TRNG" not in json.dumps(b)


def test_api_chat(monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    c = TestClient(app)
    tok = c.post("/api/auth/login", json={"username": "trnge1000", "password": settings.demo_password}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    r = c.post("/api/chat", json={"question": "Which earlier instructions were repealed by RBI/2025-26/SYN-038?",
                                  "conversation_id": "api-1"}, headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["plan"]["routes"][0] == "graph" and d["graph"]["intent"] == "supersedes"
    assert any(x["source"] == "graph" for x in d["citations"])
    r2 = c.post("/api/chat", json={"question": "What replaced it?", "conversation_id": "api-1"}, headers=h).json()
    assert r2["memory"]["follow_up"]
    assert len(c.get("/api/chat/api-1", headers=h).json()["turns"]) == 2
    assert c.post("/api/chat", json={"question": "hello?", "conversation_id": "../x"}, headers=h).status_code == 422
    assert c.post("/api/chat", json={"question": "hello there"}).status_code == 401
    tr = c.get(f"/api/trace/{d['trace_id']}", headers=h).json()["records"]
    assert any(x.get("stage") == "agent.route" for x in tr) and all(x.get("tenant_id") == "1" for x in tr if x.get("type") == "span")
    assert c.get("/api/health").json()["agent"]["graph"]["nodes"] > 200
