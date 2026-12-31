"""Phase 4 SQL tool over the tenant's banking data: read-only and tenant-safe by construction.

No SQL reaches the database without passing `validate()`, which works on the parsed query
(sqlglot), not on the text:

  1. exactly one statement, and it is a SELECT (or UNION/INTERSECT/EXCEPT of SELECTs, CTEs allowed);
     no INSERT/UPDATE/DELETE/MERGE/DDL/COPY/SET/transaction control, no SELECT INTO, no FOR UPDATE
  2. only allow-listed functions (count, sum, coalesce, ...): no pg_sleep, set_config,
     current_setting, dblink, pg_read_file or any other function outside the list
  3. only tables and views of the `bank` schema on the allow list; no pg_catalog/information_schema
  4. role limits: SUPER_ADMIN gets no customer data (as the roles table says); the audit log and
     the user table only for AUDITOR and COMPLIANCE_OFFICER; fraud alerts only for roles that may
     read the FRM topic; customer PII columns (names, dates of birth, PAN/Aadhaar tokens, phone,
     email, address, account and card numbers, counterparties, narrations) only for roles that
     serve customers. SELECT * on a table with PII counts as selecting the PII.
  5. no cross-tenant query: a literal tenant_id or tenant code other than the user's is rejected
  6. every table with a tenant_id is REWRITTEN to `(SELECT * FROM t WHERE tenant_id = <user's>) AS t`,
     and a LIMIT of SQL_MAX_ROWS is added

Then it runs:
  Postgres  as the app's own login role (never a superuser or BYPASSRLS: checked at connect),
            in a READ ONLY transaction with statement_timeout, after
            set_config('app.tenant_id', <user's tenant>), so row-level security applies as well
  SQLite    the fallback when no Postgres is reachable: a copy of the seed CSVs (data/bank.sqlite),
            opened read-only with query_only=ON; here the rewrite in step 6 is the isolation

The tenant always comes from the verified Principal, never from the question. Questions are
mapped to parameterized templates; with an LLM key, a question no template covers can be
written as SQL by the model, and that SQL goes through exactly the same validator.
"""
from __future__ import annotations
import csv, re, sqlite3, time
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

import sqlglot
from sqlglot import exp

from ..config import settings
from ..security.directory import directory
from ..security.principal import Principal
from ..tracing import stage

TENANT_TABLES = {
    "branches", "app_users", "tenant_document_acl", "customers", "kyc_documents", "accounts",
    "lending_service_providers", "loans", "loan_repayments", "cards", "transactions", "fraud_alerts",
    "regulatory_reports", "complaints", "aa_consents", "audit_log",
    # views (security_invoker in Postgres, so RLS applies to them too)
    "v_digital_loan_large_credits", "v_kyc_overdue", "v_cash_ctr_candidates", "v_complaints_past_tat",
}
GLOBAL_TABLES = {"roles", "rag_documents"}
FILTERED_GLOBAL = {"tenants"}  # has tenant_id but no RLS: rewritten to the user's own row
ALLOWED_TABLES = TENANT_TABLES | GLOBAL_TABLES | FILTERED_GLOBAL

PII_COLUMNS = {
    "customers": {"full_name", "date_of_birth", "pan_masked", "pan_token", "aadhaar_masked", "ckyc_id_synthetic",
                  "mobile_synthetic", "email", "address_line", "pincode"},
    "v_kyc_overdue": {"full_name"},
    "accounts": {"account_number"},
    "cards": {"masked_pan"},
    "kyc_documents": {"doc_number_masked"},
    "transactions": {"counterparty_name", "counterparty_ref", "utr", "device_id", "narration"},
    "loan_repayments": {"payer_account_masked"},
    "complaints": {"description"},
    "v_complaints_past_tat": {"description"},
    "audit_log": {"ip_address", "details"},
    "app_users": {"full_name", "email"},
    "lending_service_providers": {"grievance_officer", "grievance_email"},
}
NO_SQL_ROLES = {"SUPER_ADMIN"}            # "no customer data access by default"
PII_ROLES = {"COMPLIANCE_OFFICER", "PRINCIPAL_OFFICER", "BRANCH_MANAGER", "BRANCH_OPS", "GRIEVANCE_OFFICER",
             "CREDIT_MANAGER", "RISK_ANALYST"}  # work with individual customers
TABLE_ROLES = {"audit_log": {"AUDITOR", "COMPLIANCE_OFFICER"}, "app_users": {"AUDITOR", "COMPLIANCE_OFFICER"}}
TABLE_TOPIC = {"fraud_alerts": "FRM"}     # needs read access to that document topic

ALLOWED_FUNCS = {
    "Count", "Sum", "Avg", "Min", "Max", "Coalesce", "Nullif", "Round", "Lower", "Upper", "Abs", "Length",
    "Substring", "Cast", "TryCast", "Case", "If", "Extract", "DateTrunc", "TimestampTrunc", "Greatest", "Least",
    "Concat", "GroupConcat", "StringAgg", "ArrayAgg", "Date", "ToChar", "TimeToStr", "Floor", "Ceil", "Distinct",
    "CountIf", "Stddev", "Variance", "Trim", "Left", "Right", "DateDiff", "Interval", "Mod",
}
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command", "Set", "Transaction",
    "Commit", "Rollback", "Copy", "Grant", "Revoke", "Use", "Pragma", "Analyze", "TruncateTable", "Lock",
) if hasattr(exp, n))


class SqlRejected(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


@dataclass
class Validated:
    sql: str              # rewritten, tenant-scoped, in the target dialect
    original: str         # as written (template or model)
    tables: list
    limit: int


def _tenant_int(pr: Principal) -> int:
    if pr.system or not str(pr.tenant_id).isdigit():
        raise SqlRejected("no_tenant", "SQL runs only for a logged-in user of a tenant")
    return int(pr.tenant_id)


def validate(sql: str, pr: Principal, dialect: str = "postgres") -> Validated:
    """Parse, check and rewrite one query for this principal. Raises SqlRejected."""
    if pr.role in NO_SQL_ROLES:
        raise SqlRejected("role", f"role {pr.role} has no access to customer data")
    tid = _tenant_int(pr)
    if not sql or len(sql) > 5000 or "\x00" in sql:
        raise SqlRejected("size", "empty or too long")
    try:
        stmts = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as e:
        raise SqlRejected("parse", str(e).splitlines()[0][:200])
    if len(stmts) != 1:
        raise SqlRejected("statements", f"exactly one statement allowed, got {len(stmts)}")
    q = stmts[0]
    if not isinstance(q, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise SqlRejected("not_select", f"only SELECT is allowed, got {type(q).__name__.upper()}")
    for node in q.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SqlRejected("write", f"{type(node).__name__.upper()} is not allowed")
        if isinstance(node, exp.Select) and (node.args.get("into") or node.args.get("locks")):
            raise SqlRejected("write", "SELECT INTO / FOR UPDATE is not allowed")
        if isinstance(node, exp.Func) and not isinstance(node, (exp.Connector, exp.Binary)):
            name = type(node).__name__
            if isinstance(node, exp.Anonymous) or name not in ALLOWED_FUNCS:
                fname = node.name if isinstance(node, exp.Anonymous) else name
                raise SqlRejected("function", f"function {fname} is not allowed")
    ctes = {c.alias_or_name.lower() for c in q.find_all(exp.CTE)}
    tables = []
    for t in q.find_all(exp.Table):
        name = t.name.lower()
        if name in ctes and not t.args.get("db"):
            continue
        db = (t.args.get("db").name.lower() if t.args.get("db") else "")
        if t.args.get("catalog") or db not in ("", "bank"):
            raise SqlRejected("table", f"schema {db or t.args.get('catalog')} is not allowed")
        if name not in ALLOWED_TABLES:
            raise SqlRejected("table", f"table {name} is not allowed")
        if name in TABLE_ROLES and pr.role not in TABLE_ROLES[name]:
            raise SqlRejected("role", f"{pr.role} may not query {name}")
        if name in TABLE_TOPIC and TABLE_TOPIC[name] not in pr.topics:
            raise SqlRejected("role", f"{pr.role} may not query {name} (needs {TABLE_TOPIC[name]} access)")
        tables.append(name)
    if not tables:
        raise SqlRejected("table", "the query reads no table")
    # PII
    if pr.role not in PII_ROLES:
        pii = set().union(*(PII_COLUMNS.get(t, set()) for t in tables))
        for c in q.find_all(exp.Column):
            if c.name.lower() in pii:
                raise SqlRejected("pii", f"{pr.role} may not read customer PII ({c.name})")
        for st in q.find_all(exp.Star):
            par = st.parent
            if isinstance(par, exp.Column):  # t.*
                tname = par.table.lower()
                if not tname or PII_COLUMNS.get(tname) or tname not in tables:
                    raise SqlRejected("pii", f"{pr.role} may not SELECT * from a table with PII")
            elif not isinstance(par, exp.Count) and pii:
                raise SqlRejected("pii", f"{pr.role} may not SELECT * from a table with PII")
    # cross-tenant literals
    codes = {t["code"].lower(): str(k) for k, t in directory().tenants.items()}
    own_code = directory().tenants[str(tid)]["code"].lower()
    for c in q.find_all(exp.Column):
        name = c.name.lower()
        if name not in ("tenant_id", "code", "co_lender_tenant_id"):
            continue
        par = c.parent
        lits = []
        if isinstance(par, (exp.EQ, exp.NEQ, exp.In, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.Is)):
            lits = [x for x in par.find_all(exp.Literal)]
        for lit in lits:
            v = lit.this.strip().lower()
            if name in ("tenant_id",) and v != str(tid):
                raise SqlRejected("cross_tenant", f"tenant_id {lit.this} is not your tenant")
            if name == "code" and v in codes and v != own_code:
                raise SqlRejected("cross_tenant", f"tenant {lit.this.upper()} is not your tenant")
    original = q.sql("postgres")
    # rewrite: every tenant table -> its rows for this tenant only
    for t in list(q.find_all(exp.Table)):
        name = t.name.lower()
        if (name in ctes and not t.args.get("db")) or name not in (TENANT_TABLES | FILTERED_GLOBAL):
            if name in GLOBAL_TABLES:
                t.set("db", None)
            continue
        alias = t.alias or name
        sub = exp.select("*").from_(exp.to_table(name)).where(
            exp.EQ(this=exp.column("tenant_id"), expression=exp.Literal.number(tid))).subquery(alias)
        t.replace(sub)
    limit = settings.sql_max_rows
    if isinstance(q, exp.Select):
        cur = q.args.get("limit")
        try:
            n = int(cur.expression.this) if cur is not None else None
        except Exception:
            n = None
        if n is None or n > limit:
            q = q.limit(limit + 1)  # one more, to know if it was cut
    else:
        q = exp.select("*").from_(q.subquery("u")).limit(limit + 1)
    return Validated(q.sql(dialect), original, sorted(set(tables)), limit)


# ---------------------------------------------------------------- executors

class PostgresExecutor:
    name = "postgres"

    def __init__(self, url: str):
        import psycopg
        self.url = url
        with psycopg.connect(url, connect_timeout=3) as c:
            row = c.execute("SELECT rolsuper, rolbypassrls, current_user FROM pg_roles WHERE rolname = current_user").fetchone()
        if row and (row[0] or row[1]):
            # a superuser or BYPASSRLS role would ignore row-level security: refuse to use it
            raise RuntimeError(f"DATABASE_URL logs in as {row[2]}, which bypasses row-level security; "
                               "use the app role made by scripts/setup_db.py")
        self.user = row[2] if row else "?"

    def run(self, v: Validated, params: dict, pr: Principal):
        import psycopg
        with psycopg.connect(self.url, connect_timeout=3, autocommit=False) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('statement_timeout', %s, true), set_config('app.tenant_id', %s, true),"
                            " set_config('search_path', 'bank', true)", (str(settings.sql_timeout_ms), str(int(pr.tenant_id))))
                cur.execute(v.sql, params)
                cols = [d.name for d in cur.description]
                rows = cur.fetchall()
            conn.rollback()
        return cols, [list(r) for r in rows]


class SqliteExecutor:
    name = "sqlite"

    def __init__(self, path):
        if not path.exists():
            build_sqlite(path)
        self.path = path

    def run(self, v: Validated, params: dict, pr: Principal):
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        try:
            conn.execute("PRAGMA query_only = ON")
            deadline = time.monotonic() + settings.sql_timeout_ms / 1000
            conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
            cur = conn.execute(v.sql, {k: (str(x) if isinstance(x, date) else x) for k, x in params.items()})
            cols = [d[0] for d in cur.description]
            rows = [list(r) for r in cur.fetchall()]
        finally:
            conn.close()
        return cols, rows


def _sqlite_value(x: str):
    if x == "":
        return None
    if x in ("True", "False"):
        return 1 if x == "True" else 0
    try:
        return int(x) if re.fullmatch(r"-?\d+", x) else float(x) if re.fullmatch(r"-?\d+\.\d*", x) else x
    except ValueError:
        return x


SQLITE_VIEWS = [
    """CREATE VIEW v_digital_loan_large_credits AS
       SELECT t.tenant_id, t.txn_id, t.account_id, l.loan_id, l.channel AS loan_channel, t.channel, t.amount, t.txn_ts,
              (t.amount > 500000) AS flag_rule_in_force, (t.amount > 200000) AS flag_rule_from_2027_04_01
       FROM transactions t JOIN loans l ON l.repayment_account_id = t.account_id AND l.tenant_id = t.tenant_id
       WHERE l.channel IN ('digital_own','digital_lsp') AND t.channel IN ('UPI','IMPS') AND t.direction = 'CR'
         AND t.status = 'success'""",
    """CREATE VIEW v_kyc_overdue AS
       SELECT tenant_id, customer_id, full_name, risk_category, kyc_last_updated,
              date(kyc_last_updated, CASE risk_category WHEN 'high' THEN '+18 months' WHEN 'medium' THEN '+84 months'
                   ELSE '+120 months' END) AS kyc_due_on
       FROM customers WHERE status = 'active' AND date(kyc_last_updated, CASE risk_category WHEN 'high' THEN '+18 months'
                   WHEN 'medium' THEN '+84 months' ELSE '+120 months' END) < '2026-12-27'""",
    """CREATE VIEW v_cash_ctr_candidates AS
       SELECT tenant_id, account_id, substr(value_date, 1, 7) || '-01' AS month, sum(amount) AS cash_total,
              count(*) AS cash_txns
       FROM transactions WHERE channel = 'CASH' AND status = 'success'
       GROUP BY tenant_id, account_id, substr(value_date, 1, 7) HAVING sum(amount) > 1000000""",
    """CREATE VIEW v_complaints_past_tat AS
       SELECT c.*, julianday(coalesce(substr(c.resolved_at, 1, 19), '2026-12-27')) - julianday(substr(c.received_at, 1, 19)) AS age
       FROM complaints c
       WHERE julianday(coalesce(substr(c.resolved_at, 1, 19), '2026-12-27')) - julianday(substr(c.received_at, 1, 19)) > 30""",
]


def build_sqlite(path=None) -> dict:
    """data/bank.sqlite from the Postgres seed CSVs: same tables, columns and views."""
    path = path or settings.sqlite_path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    counts = {}
    order = ["tenants", "roles", "rag_documents", "branches", "app_users", "tenant_document_acl", "customers",
             "kyc_documents", "accounts", "lending_service_providers", "loans", "loan_repayments", "cards",
             "transactions", "fraud_alerts", "regulatory_reports", "complaints", "aa_consents", "audit_log"]
    for t in order:
        f = settings.directory_dir / f"{t}.csv"
        with open(f, newline="", encoding="utf-8") as fh:
            r = csv.reader(fh)
            cols = next(r)
            conn.execute(f"CREATE TABLE {t} ({', '.join(cols)})")
            rows = [[_sqlite_value(x) for x in row] for row in r]
            conn.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(cols))})", rows)
            counts[t] = len(rows)
            if "tenant_id" in cols:
                conn.execute(f"CREATE INDEX ix_{t}_tenant ON {t} (tenant_id)")
    for v in SQLITE_VIEWS:
        conn.execute(v)
    conn.commit()
    conn.close()
    tmp.replace(path)
    return counts


@lru_cache(maxsize=1)
def executor():
    want = settings.sql_backend
    if want in ("auto", "postgres") and settings.database_url:
        try:
            return PostgresExecutor(settings.database_url)
        except Exception:
            if want == "postgres":
                raise
    elif want == "postgres":
        raise RuntimeError("SQL_BACKEND=postgres but DATABASE_URL is not set")
    return SqliteExecutor(settings.sqlite_path)


# ---------------------------------------------------------------- templates

@dataclass
class Query:
    label: str
    sql: str
    params: dict = field(default_factory=dict)


@dataclass
class Template:
    id: str
    description: str
    match: "callable"
    build: "callable"          # (question, principal) -> (list[Query], context dict)
    summarize: "callable"      # (results, context, principal) -> list[str]


def _days_before(d: str, months: int) -> str:
    y, m, dd = map(int, d.split("-"))
    m -= months
    while m <= 0:
        m += 12; y -= 1
    import calendar
    return date(y, m, min(dd, calendar.monthrange(y, m)[1])).isoformat()


def _money(v: str | None) -> float | None:
    if not v:
        return None
    m = re.search(r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s*(lakh|crore)?", v, re.I)
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return n * {"lakh": 1e5, "crore": 1e7}.get((m.group(2) or "").lower(), 1)


def _months(v: str | None) -> int | None:
    m = re.search(r"(\d+)\s*months?", v or "", re.I)
    return int(m.group(1)) if m else None


def _rule(pr: Principal, parameter_words: str):
    """In-force value of a rule from the knowledge graph, as the principal may see it."""
    from . import kg
    g = kg.backend()
    sys_pr = pr if pr.topics else Principal.system_principal()
    rule, _ = kg.match_rule(g, sys_pr, parameter_words)
    return kg.rule_timeline(g, pr, rule) if rule else None


def _cue(*patterns):
    rx = [re.compile(p, re.I) for p in patterns]
    return lambda q: all(r.search(q) for r in rx)


def _fmt_int(n):
    return f"{int(n or 0):,}"


def inr(x: float) -> str:
    """Rs 5,00,000 (Indian digit grouping)."""
    n = int(round(x or 0))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = head + "," + tail
    return "Rs " + s


# 1. open fraud alerts
def _b_alerts(q, pr):
    return [Query("by_severity", "SELECT severity, count(*) AS alerts FROM fraud_alerts "
                                 "WHERE status IN ('open', 'under_review') GROUP BY severity ORDER BY alerts DESC")], {}


def _s_alerts(res, ctx, pr):
    rows = res["by_severity"]["rows"]
    total = sum(r[1] for r in rows)
    parts = ", ".join(f"{r[1]} {r[0]}" for r in rows)
    return [f"{pr.tenant_name} has {total} open fraud alerts (status open or under review)" + (f": {parts}." if parts else ".")]


# 2. digital loan UPI/IMPS credits
def _b_dl(q, pr):
    tl = _rule(pr, "single UPI or IMPS credit in a borrower account above which an alert is raised")
    now = _money((tl or {}).get("current", {}) and tl["current"]["value"]) or 500000.0
    fut = [(f["effective_date"], _money(f["value"])) for f in (tl or {}).get("future", []) if _money(f["value"])]
    future_on, future = (fut[0] if fut else (None, None))
    lo = min(x for x in (now, future) if x)
    sql = ("SELECT count(*) AS credits_above_lowest, "
           "sum(CASE WHEN t.amount > %(now)s THEN 1 ELSE 0 END) AS flagged_in_force, "
           "sum(CASE WHEN t.amount > %(future)s THEN 1 ELSE 0 END) AS flagged_future "
           "FROM transactions t JOIN loans l ON l.repayment_account_id = t.account_id AND l.tenant_id = t.tenant_id "
           "WHERE l.channel IN ('digital_own', 'digital_lsp') AND t.channel IN ('UPI', 'IMPS') "
           "AND t.direction = 'CR' AND t.status = 'success' AND t.amount > %(lo)s")
    return [Query("counts", sql, {"now": now, "future": future or now, "lo": lo})], {
        "now": now, "future": future, "future_on": future_on, "rule": tl}


def _s_dl(res, ctx, pr):
    r = res["counts"]["rows"][0]
    out = [f"In force today the alert threshold is a single UPI/IMPS credit above {inr(ctx['now'])} "
           f"(from the knowledge graph); {pr.tenant_name} has {_fmt_int(r[1])} such credits into accounts linked to digital loans."]
    if ctx.get("future"):
        out.append(f"From {ctx['future_on']} the threshold falls to {inr(ctx['future'])}; {_fmt_int(r[2])} credits would be flagged under that rule.")
    return out


# 3. high-risk KYC overdue
def _b_kyc(q, pr):
    risk = "medium" if re.search(r"medium", q, re.I) else "low" if re.search(r"\blow[- ]risk", q, re.I) else "high"
    tl = _rule(pr, f"periodic updation interval for {risk}-risk customers")
    months = _months((tl or {}).get("current", {}) and tl["current"]["value"]) or {"high": 18, "medium": 84, "low": 120}[risk]
    cutoff = _days_before(settings.corpus_date, months)
    qs = [Query("count", "SELECT count(*) AS overdue FROM customers WHERE status = 'active' "
                         "AND risk_category = %(risk)s AND kyc_last_updated < %(cutoff)s",
                {"risk": risk, "cutoff": cutoff})]
    cols = "customer_id, full_name, kyc_last_updated" if pr.role in PII_ROLES else "customer_id, kyc_last_updated"
    qs.append(Query("list", f"SELECT {cols} FROM customers WHERE status = 'active' AND risk_category = %(risk)s "
                            "AND kyc_last_updated < %(cutoff)s ORDER BY kyc_last_updated, customer_id LIMIT 20",
                    {"risk": risk, "cutoff": cutoff}))
    return qs, {"risk": risk, "months": months, "cutoff": cutoff, "rule": tl}


def _s_kyc(res, ctx, pr):
    n = res["count"]["rows"][0][0]
    src = ctx["rule"]["current"]["doc"]["ref_no"] if ctx.get("rule") and ctx["rule"].get("current") else "the KYC Master Direction"
    s = [f"The periodic updation interval in force for {ctx['risk']}-risk customers is {ctx['months']} months ({src}), "
         f"so KYC last updated before {ctx['cutoff']} is overdue. {pr.tenant_name} has {_fmt_int(n)} active "
         f"{ctx['risk']}-risk customers overdue."]
    if pr.role not in PII_ROLES:
        s.append("Customer names are hidden for your role.")
    s.append("You only see your own bank's customers.")
    return s


# 4. cash transactions above the CTR threshold
def _b_ctr(q, pr):
    tl = _rule(pr, "cash transaction reporting threshold single or integrally connected in a month")
    th = _money((tl or {}).get("current", {}) and tl["current"]["value"]) or 1000000.0
    sql = ("SELECT account_id, substring(CAST(value_date AS TEXT), 1, 7) AS month, sum(amount) AS cash_total, "
           "count(*) AS cash_txns FROM transactions WHERE channel = 'CASH' AND status = 'success' "
           "GROUP BY account_id, substring(CAST(value_date AS TEXT), 1, 7) HAVING sum(amount) > %(th)s "
           "ORDER BY cash_total DESC")
    return [Query("accounts", sql, {"th": th})], {"th": th, "rule": tl}


def _s_ctr(res, ctx, pr):
    rows = res["accounts"]["rows"]
    return [f"{len(rows)} account-months at {pr.tenant_name} have cash deposits above {inr(ctx['th'])} in a month "
            "(the CTR threshold in force), which makes them Cash Transaction Report candidates."]


# 5. complaints open past 30 days
def _b_cmp(q, pr):
    cutoff = (date.fromisoformat(settings.corpus_date) - timedelta(days=30)).isoformat()
    return [Query("by_status", "SELECT status, count(*) AS complaints FROM complaints "
                               "WHERE status IN ('open', 'escalated_io', 'escalated_rbio') AND received_at < %(cutoff)s "
                               "GROUP BY status ORDER BY complaints DESC", {"cutoff": cutoff})], {"cutoff": cutoff}


def _s_cmp(res, ctx, pr):
    rows = res["by_status"]["rows"]
    return [f"{sum(r[1] for r in rows)} complaints at {pr.tenant_name} have been unresolved for more than 30 days "
            f"(received before {ctx['cutoff']})" + (": " + ", ".join(f"{r[1]} {r[0]}" for r in rows) + "." if rows else ".")]


# 6. overdue regulatory returns
def _b_ret(q, pr):
    return [Query("returns", "SELECT report_type, count(*) AS reports FROM regulatory_reports "
                             "WHERE status IN ('overdue', 'pending') AND due_date < %(today)s "
                             "GROUP BY report_type ORDER BY reports DESC", {"today": settings.corpus_date})], {}


def _s_ret(res, ctx, pr):
    rows = res["returns"]["rows"]
    return [f"{sum(r[1] for r in rows)} regulatory returns of {pr.tenant_name} are past their due date and not submitted"
            + (": " + ", ".join(f"{r[1]} {r[0]}" for r in rows) + "." if rows else ".")]


# 7. simple counts
_COUNTS = [
    ("customers", r"\bcustomers?\b", "SELECT risk_category, count(*) AS customers FROM customers WHERE status = 'active' GROUP BY risk_category ORDER BY customers DESC"),
    ("loans", r"\bloans?\b", "SELECT asset_class, count(*) AS loans FROM loans WHERE status = 'active' GROUP BY asset_class ORDER BY loans DESC"),
    ("accounts", r"\baccounts?\b", "SELECT account_type, count(*) AS accounts FROM accounts WHERE status = 'active' GROUP BY account_type ORDER BY accounts DESC"),
    ("cards", r"\bcards?\b", "SELECT card_type, count(*) AS cards FROM cards WHERE status = 'active' GROUP BY card_type ORDER BY cards DESC"),
]


def _b_count(q, pr):
    for what, rx, sql in _COUNTS:
        if re.search(rx, q, re.I):
            return [Query("counts", sql)], {"what": what}
    return [], {}


def _s_count(res, ctx, pr):
    rows = res["counts"]["rows"]
    return [f"{pr.tenant_name} has {sum(r[1] for r in rows):,} active {ctx['what']}: " +
            ", ".join(f"{r[1]:,} {r[0]}" for r in rows) + "."]


TEMPLATES = [
    Template("open_fraud_alerts", "open fraud alerts by severity",
             _cue(r"fraud alerts?|\balerts?\b"), _b_alerts, _s_alerts),
    Template("digital_loan_large_credits", "UPI/IMPS credits into digital-loan accounts above the alert threshold",
             _cue(r"digital (?:loan|lending)", r"\b(?:upi|imps|credits?)\b"), _b_dl, _s_dl),
    Template("kyc_overdue", "customers whose periodic KYC updation is overdue",
             _cue(r"\bkyc\b|periodic updation|re-?kyc", r"overdue|due|pending|past|lapsed|expired"), _b_kyc, _s_kyc),
    Template("cash_ctr_candidates", "accounts with monthly cash deposits above the CTR threshold",
             _cue(r"\bcash\b|\bctr\b", r"above|over|exceed|threshold|candidates?|ctr|reportable"), _b_ctr, _s_ctr),
    Template("complaints_past_tat", "complaints unresolved for more than 30 days",
             _cue(r"complaints?", r"30 days|past|overdue|pending|unresolved|open|tat|turn-?around"), _b_cmp, _s_cmp),
    Template("overdue_returns", "regulatory returns past their due date",
             _cue(r"returns?|regulatory reports?", r"overdue|late|pending|not (?:yet )?submitted|past"), _b_ret, _s_ret),
    Template("counts", "counts of active customers, loans, accounts or cards",
             _cue(r"how many|number of|count|total", r"\b(?:customers?|loans?|accounts?|cards?)\b"), _b_count, _s_count),
]


def match_template(question: str) -> Template | None:
    for t in TEMPLATES:
        if t.match(question):
            return t
    return None


# ---------------------------------------------------------------- the tool

@dataclass
class SqlResult:
    ok: bool
    template: str | None = None
    backend: str = ""
    queries: list = field(default_factory=list)   # [{label, sql (as validated, before the tenant rewrite), params, columns, rows, truncated}]
    facts: list = field(default_factory=list)
    refused: str | None = None                    # reason code
    detail: str = ""

    def public(self) -> dict:
        return {"ok": self.ok, "template": self.template, "backend": self.backend, "refused": self.refused,
                "detail": self.detail, "facts": self.facts,
                "queries": [{k: v for k, v in q.items() if k != "rewritten"} for q in self.queries]}


def _pg_down(e: Exception) -> bool:
    """Errors that mean the database (not the query) is the problem."""
    names = {c.__name__ for c in type(e).__mro__}
    if "QueryCanceled" in names:          # statement_timeout: the query was too slow, not the server
        return False
    return bool(names & {"OperationalError", "InterfaceError", "ConnectionTimeout", "TimeoutError",
                         "ConnectionError", "OSError"})


def _pg_transient(e: Exception) -> bool:
    return _pg_down(e)


def run_query(sql: str, params: dict, pr: Principal, label: str = "query") -> dict:
    ex = executor()
    v = validate(sql, pr, "sqlite" if ex.name == "sqlite" else "postgres")
    if ex.name == "postgres":
        # phase 5: behind the postgres breaker; a connection problem is retried once, a bad query isn't
        from .. import resilience
        cols, rows = resilience.call("postgres", ex.run, v, params, pr, retry_on=_pg_transient, counts=_pg_down)
    else:
        cols, rows = ex.run(v, params, pr)
    truncated = len(rows) > v.limit
    rows = rows[: v.limit]
    rows = [[(float(x) if hasattr(x, "as_integer_ratio") and not isinstance(x, (int, float)) else
              x.isoformat() if hasattr(x, "isoformat") else x) for x in r] for r in rows]
    return {"label": label, "sql": v.original, "rewritten": v.sql, "params": params, "tables": v.tables,
            "columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated}


def answer(question: str, pr: Principal, sql: str | None = None, llm=None) -> SqlResult:
    """Answer a data question for this principal: a template, else (with an LLM) model-written SQL."""
    with stage("sql.query", input=question) as s:
        try:
            ex = executor()
        except Exception as e:
            s.status = "error"; s.note(reason=str(e)[:200])
            return SqlResult(False, refused="unavailable", detail=f"the database is not available: {e}"[:300])
        res = SqlResult(False, backend=ex.name)
        try:
            if pr.role in NO_SQL_ROLES:
                raise SqlRejected("role", f"role {pr.role} has no access to customer data")
            _tenant_int(pr)
            t = match_template(question) if sql is None else None
            ctx = {}
            if t:
                queries, ctx = t.build(question, pr)
                res.template = t.id
            elif sql is not None:
                queries, res.template = [Query("query", sql)], "given"
            elif llm is not None:
                written = llm.write_sql(question, pr)
                queries, res.template = [Query("query", written)], "llm"
            else:
                queries = []
            if not queries:
                res.refused = "no_template"
                res.detail = "no data query matches this question (with an LLM key, the model can write one)"
                s.status = "skipped"; s.note(reason=res.refused)
                return res
            out = {}
            for qy in queries:
                with stage(f"sql.execute.{qy.label}", input=qy.sql) as s2:
                    r = run_query(qy.sql, qy.params, pr, qy.label)
                    s2.note(backend=ex.name, tables=r["tables"], rows=r["row_count"], truncated=r["truncated"],
                            tenant_id=pr.tenant_id)
                    s2.set_output(r["rows"][:3])
                out[qy.label] = r
                res.queries.append(r)
            if t:
                res.facts = t.summarize(out, ctx, pr)
            else:
                r = res.queries[0]
                res.facts = [f"The query returned {r['row_count']} row(s) for {pr.tenant_name}."]
            res.ok = True
        except SqlRejected as e:
            res.refused, res.detail = e.code, e.detail
            s.status = "skipped"
            s.note(rejected=e.code, detail=e.detail)
            return res
        except Exception as e:
            from ..resilience import BreakerOpen, DependencyError
            if isinstance(e, (BreakerOpen, DependencyError)):
                # phase 5: the database is down or its circuit is open. No silent switch to SQLite:
                # there, tenant isolation would rest on the query rewrite alone, without row-level security
                res.refused = "unavailable"
                res.detail = ("the bank's database is temporarily unavailable"
                              + (f" (next try in {e.retry_in:.0f}s)" if isinstance(e, BreakerOpen) else ""))
                s.status = "fallback" if isinstance(e, BreakerOpen) else "error"
                s.note(reason=str(e)[:300], degraded=True)
                return res
            res.refused, res.detail = "error", f"{type(e).__name__}: {e}"[:300]
            s.status = "error"; s.note(error=res.detail)
            return res
        s.note(backend=ex.name, template=res.template, queries=len(res.queries), ok=res.ok)
        s.set_output(res.facts)
    return res


def status() -> dict:
    try:
        ex = executor()
        return {"backend": ex.name, "user": getattr(ex, "user", None)}
    except Exception as e:
        return {"backend": "unavailable", "error": str(e)[:200]}
