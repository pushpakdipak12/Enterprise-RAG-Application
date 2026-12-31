"""The ops database: a small SQLite file (OPS_DB_PATH, default data/ops.sqlite) with

    query_costs         one row per answered question: who (tenant, user, role), endpoint, cache hit,
                        degraded, knows, LLM calls, tokens in and out, cost in USD, latency
    query_cost_models   the same cost split by provider, model and purpose (answer, route, grade, ...)
    feedback            thumbs up or down per (trace, user), with an optional PII-masked comment
    live_samples        live answers kept for quality scoring: question, answer, the passages and facts
                        it was given, the offline faithfulness score (and a judge's, from score_live.py)

Every read takes a tenant id and filters on it; the API passes the tenant from the verified token,
so one bank never sees another bank's costs, feedback or samples.
Writes are wrapped by the caller (recorder.py) so a failing write never breaks an answer.
Phase 7 hook: point OPS_DB_PATH at a shared volume, or swap this module for Postgres.
"""
from __future__ import annotations
import json, sqlite3, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import settings

_LOCK = threading.RLock()
_CONN: sqlite3.Connection | None = None
_PATH: Path | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS query_costs (
    trace_id TEXT PRIMARY KEY, ts REAL NOT NULL, day TEXT NOT NULL,
    tenant_id TEXT, user_id TEXT, role TEXT, endpoint TEXT,
    cache_hit INTEGER DEFAULT 0, degraded INTEGER DEFAULT 0, knows INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0,
    llm_calls INTEGER DEFAULT 0, tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0,
    tokens_estimated INTEGER DEFAULT 0, unpriced_calls INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0,
    latency_ms REAL);
CREATE INDEX IF NOT EXISTS ix_qc_tenant_ts ON query_costs(tenant_id, ts);
CREATE TABLE IF NOT EXISTS query_cost_models (
    trace_id TEXT NOT NULL, tenant_id TEXT, ts REAL, provider TEXT, model TEXT, purpose TEXT,
    calls INTEGER, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, priced INTEGER,
    PRIMARY KEY (trace_id, provider, model, purpose));
CREATE INDEX IF NOT EXISTS ix_qcm_tenant_ts ON query_cost_models(tenant_id, ts);
CREATE TABLE IF NOT EXISTS feedback (
    trace_id TEXT NOT NULL, user_id TEXT NOT NULL, tenant_id TEXT NOT NULL, role TEXT,
    rating TEXT NOT NULL, comment TEXT, ts REAL NOT NULL, day TEXT NOT NULL,
    PRIMARY KEY (trace_id, user_id));
CREATE INDEX IF NOT EXISTS ix_fb_tenant_ts ON feedback(tenant_id, ts);
CREATE TABLE IF NOT EXISTS live_samples (
    trace_id TEXT PRIMARY KEY, ts REAL NOT NULL, day TEXT NOT NULL, tenant_id TEXT, endpoint TEXT,
    reason TEXT, question TEXT, answer TEXT, contexts TEXT, knows INTEGER,
    faithfulness REAL, claims INTEGER, unsupported TEXT, scorer TEXT,
    judge_faithfulness REAL, judge TEXT, judged_at REAL, feedback TEXT);
CREATE INDEX IF NOT EXISTS ix_ls_tenant_ts ON live_samples(tenant_id, ts);
"""


def _offset() -> timezone:
    s = (settings.report_utc_offset or "+00:00").strip()
    try:
        sign = -1 if s.startswith("-") else 1
        h, m = s.lstrip("+-").split(":")
        return timezone(sign * timedelta(hours=int(h), minutes=int(m)))
    except Exception:
        return timezone.utc


def day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, _offset()).date().isoformat()


def set_path(path: Path | str | None):
    """Use another file (tests). None = OPS_DB_PATH."""
    global _CONN, _PATH
    with _LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass
        _CONN, _PATH = None, Path(path) if path else None


def conn() -> sqlite3.Connection:
    global _CONN
    with _LOCK:
        if _CONN is None:
            p = _PATH or settings.ops_db_path
            p.parent.mkdir(parents=True, exist_ok=True)
            c = sqlite3.connect(str(p), check_same_thread=False, timeout=5)
            c.row_factory = sqlite3.Row
            try:
                c.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            c.executescript(SCHEMA)
            _CONN = c
        return _CONN


def _rows(sql: str, args=()) -> list[dict]:
    with _LOCK:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


# ------------------------------------------------------------------ cost ledger

def record_cost(row: dict, models: list[dict]):
    ts = row.get("ts") or time.time()
    cols = ["trace_id", "ts", "day", "tenant_id", "user_id", "role", "endpoint", "cache_hit", "degraded", "knows",
            "blocked", "llm_calls", "tokens_in", "tokens_out", "tokens_estimated", "unpriced_calls", "cost_usd",
            "latency_ms"]
    vals = {**row, "ts": ts, "day": day_of(ts)}
    with _LOCK:
        c = conn()
        c.execute(f"INSERT OR REPLACE INTO query_costs ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [vals.get(k) for k in cols])
        c.execute("DELETE FROM query_cost_models WHERE trace_id = ?", (row["trace_id"],))
        for m in models:
            c.execute("INSERT OR REPLACE INTO query_cost_models VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (row["trace_id"], row.get("tenant_id"), ts, m["provider"], m["model"], m.get("purpose") or "",
                       m["calls"], m["tokens_in"], m["tokens_out"], m["cost_usd"], int(bool(m.get("priced", True)))))
        c.commit()


def trace_owner(trace_id: str) -> dict | None:
    r = _rows("SELECT trace_id, tenant_id, user_id, role, endpoint, blocked FROM query_costs WHERE trace_id = ?",
              (trace_id,))
    return r[0] if r else None


GROUPS = {"day": "day", "user": "user_id", "role": "role", "endpoint": "endpoint"}


def cost_summary(tenant_id: str, days: int = 30, group_by: str = "day") -> dict:
    since = time.time() - max(1, days) * 86400
    agg = ("COUNT(*) AS queries, SUM(llm_calls) AS llm_calls, SUM(tokens_in) AS tokens_in, "
           "SUM(tokens_out) AS tokens_out, ROUND(SUM(cost_usd), 8) AS cost_usd, SUM(cache_hit) AS cache_hits, "
           "SUM(blocked) AS blocked, SUM(degraded) AS degraded, SUM(unpriced_calls) AS unpriced_calls, "
           "SUM(tokens_estimated) AS estimated")
    total = _rows(f"SELECT {agg} FROM query_costs WHERE tenant_id = ? AND ts >= ?", (str(tenant_id), since))[0]
    if group_by == "model":
        groups = _rows("SELECT provider, model, purpose, SUM(calls) AS llm_calls, SUM(tokens_in) AS tokens_in, "
                       "SUM(tokens_out) AS tokens_out, ROUND(SUM(cost_usd), 8) AS cost_usd, MIN(priced) AS priced "
                       "FROM query_cost_models WHERE tenant_id = ? AND ts >= ? GROUP BY provider, model, purpose "
                       "ORDER BY cost_usd DESC", (str(tenant_id), since))
    else:
        col = GROUPS.get(group_by)
        if col is None:
            raise ValueError(f"group_by must be one of {sorted([*GROUPS, 'model'])}")
        groups = _rows(f"SELECT {col} AS {group_by}, {agg} FROM query_costs WHERE tenant_id = ? AND ts >= ? "
                       f"GROUP BY {col} ORDER BY {'day' if col == 'day' else 'cost_usd DESC'}", (str(tenant_id), since))
    for g in [total, *groups]:
        for k, v in list(g.items()):
            if v is None and k not in ("purpose", "role", "user", "endpoint", "day"):
                g[k] = 0
        if g.get("queries"):
            g["cost_per_query_usd"] = round((g.get("cost_usd") or 0) / g["queries"], 8)
    return {"total": total, "groups": groups}


def recent_costs(tenant_id: str, limit: int = 50, user_id: str | None = None) -> list[dict]:
    q = "SELECT * FROM query_costs WHERE tenant_id = ?"
    args: list = [str(tenant_id)]
    if user_id:
        q += " AND user_id = ?"; args.append(str(user_id))
    q += " ORDER BY ts DESC LIMIT ?"; args.append(int(limit))
    rows = _rows(q, args)
    if rows:
        ids = [r["trace_id"] for r in rows]
        ms = _rows(f"SELECT * FROM query_cost_models WHERE trace_id IN ({','.join('?' * len(ids))})", ids)
        by: dict = {}
        for m in ms:
            by.setdefault(m["trace_id"], []).append({k: m[k] for k in ("provider", "model", "purpose", "calls",
                                                                        "tokens_in", "tokens_out", "cost_usd", "priced")})
        for r in rows:
            r["models"] = by.get(r["trace_id"], [])
    return rows


def cost_today_by_tenant() -> list[dict]:
    """Totals for the current report day, all tenants (for /metrics only: counts and sums, no ids)."""
    return _rows("SELECT tenant_id, COUNT(*) AS queries, ROUND(SUM(cost_usd), 8) AS cost_usd FROM query_costs "
                 "WHERE day = ? GROUP BY tenant_id", (day_of(time.time()),))


# ------------------------------------------------------------------ feedback

def put_feedback(trace_id: str, user_id: str, tenant_id: str, role: str, rating: str, comment: str | None) -> dict:
    ts = time.time()
    with _LOCK:
        c = conn()
        prev = c.execute("SELECT rating FROM feedback WHERE trace_id = ? AND user_id = ?", (trace_id, user_id)).fetchone()
        c.execute("INSERT OR REPLACE INTO feedback VALUES (?,?,?,?,?,?,?,?)",
                  (trace_id, str(user_id), str(tenant_id), role, rating, comment, ts, day_of(ts)))
        c.execute("UPDATE live_samples SET feedback = ? WHERE trace_id = ?", (rating, trace_id))
        c.commit()
    return {"trace_id": trace_id, "rating": rating, "previous": prev["rating"] if prev else None, "ts": ts}


def feedback_list(tenant_id: str, limit: int = 100, days: int = 30) -> dict:
    since = time.time() - max(1, days) * 86400
    entries = _rows("SELECT trace_id, user_id, role, rating, comment, ts, day FROM feedback WHERE tenant_id = ? "
                    "AND ts >= ? ORDER BY ts DESC LIMIT ?", (str(tenant_id), since, int(limit)))
    s = _rows("SELECT SUM(rating = 'up') AS up, SUM(rating = 'down') AS down FROM feedback WHERE tenant_id = ? AND ts >= ?",
              (str(tenant_id), since))[0]
    up, down = s["up"] or 0, s["down"] or 0
    by_day = _rows("SELECT day, SUM(rating = 'up') AS up, SUM(rating = 'down') AS down FROM feedback "
                   "WHERE tenant_id = ? AND ts >= ? GROUP BY day ORDER BY day", (str(tenant_id), since))
    return {"summary": {"up": up, "down": down, "up_rate": round(up / (up + down), 3) if up + down else None},
            "by_day": by_day, "entries": entries}


# ------------------------------------------------------------------ live samples

def put_sample(row: dict):
    ts = row.get("ts") or time.time()
    cols = ["trace_id", "ts", "day", "tenant_id", "endpoint", "reason", "question", "answer", "contexts", "knows",
            "faithfulness", "claims", "unsupported", "scorer", "feedback"]
    vals = {**row, "ts": ts, "day": day_of(ts), "contexts": json.dumps(row.get("contexts") or [], ensure_ascii=False),
            "unsupported": json.dumps(row.get("unsupported") or [], ensure_ascii=False)}
    with _LOCK:
        c = conn()
        c.execute(f"INSERT OR IGNORE INTO live_samples ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [vals.get(k) for k in cols])
        if row.get("feedback"):
            c.execute("UPDATE live_samples SET feedback = ? WHERE trace_id = ?", (row["feedback"], row["trace_id"]))
        if settings.online_samples_keep_days > 0:
            c.execute("DELETE FROM live_samples WHERE ts < ?", (time.time() - settings.online_samples_keep_days * 86400,))
        c.commit()


def samples(tenant_id: str | None, limit: int = 50, unjudged: bool = False, with_text: bool = False) -> list[dict]:
    cols = "*" if with_text else ("trace_id, ts, day, tenant_id, endpoint, reason, knows, faithfulness, claims, "
                                  "unsupported, scorer, judge_faithfulness, judge, feedback")
    q, args = f"SELECT {cols} FROM live_samples WHERE 1=1", []
    if tenant_id is not None:
        q += " AND tenant_id = ?"; args.append(str(tenant_id))
    if unjudged:
        q += " AND judge_faithfulness IS NULL"
    q += " ORDER BY ts DESC LIMIT ?"; args.append(int(limit))
    out = _rows(q, args)
    for r in out:
        for k in ("contexts", "unsupported"):
            if isinstance(r.get(k), str):
                try:
                    r[k] = json.loads(r[k])
                except ValueError:
                    pass
    return out


def set_judge(trace_id: str, score: float | None, judge: str):
    with _LOCK:
        c = conn()
        c.execute("UPDATE live_samples SET judge_faithfulness = ?, judge = ?, judged_at = ? WHERE trace_id = ?",
                  (score, judge, time.time(), trace_id))
        c.commit()


def sample_summary(tenant_id: str, days: int = 30) -> dict:
    since = time.time() - max(1, days) * 86400
    r = _rows("SELECT COUNT(*) AS samples, AVG(faithfulness) AS faithfulness, AVG(judge_faithfulness) AS judge_faithfulness, "
              "SUM(judge_faithfulness IS NOT NULL) AS judged FROM live_samples WHERE tenant_id = ? AND ts >= ?",
              (str(tenant_id), since))[0]
    for k in ("faithfulness", "judge_faithfulness"):
        if r[k] is not None:
            r[k] = round(r[k], 3)
    r["by_day"] = _rows("SELECT day, COUNT(*) AS samples, ROUND(AVG(faithfulness), 3) AS faithfulness FROM live_samples "
                        "WHERE tenant_id = ? AND ts >= ? GROUP BY day ORDER BY day", (str(tenant_id), since))
    return r


# ------------------------------------------------------------------ evaluation tab (any window, in seconds)

def costs_since(tenant_id: str, since: float) -> list[dict]:
    """Ledger rows of one bank since a time: one per answered question (cost, latency, cache hit)."""
    return _rows("SELECT trace_id, ts, endpoint, cache_hit, degraded, knows, blocked, llm_calls, tokens_in, tokens_out, "
                 "cost_usd, unpriced_calls, latency_ms FROM query_costs WHERE tenant_id = ? AND ts >= ? ORDER BY ts",
                 (str(tenant_id), since))


def feedback_since(tenant_id: str, since: float) -> dict:
    r = _rows("SELECT SUM(rating = 'up') AS up, SUM(rating = 'down') AS down FROM feedback WHERE tenant_id = ? AND ts >= ?",
              (str(tenant_id), since))[0]
    up, down = r["up"] or 0, r["down"] or 0
    return {"up": up, "down": down, "up_rate": round(up / (up + down), 3) if up + down else None}


def samples_since(tenant_id: str, since: float) -> dict:
    r = _rows("SELECT COUNT(*) AS samples, AVG(faithfulness) AS faithfulness, AVG(judge_faithfulness) AS judge_faithfulness, "
              "SUM(judge_faithfulness IS NOT NULL) AS judged, SUM(faithfulness < 1) AS with_unsupported, "
              "SUM(faithfulness IS NOT NULL) AS scored FROM live_samples WHERE tenant_id = ? AND ts >= ?",
              (str(tenant_id), since))[0]
    for k in ("faithfulness", "judge_faithfulness"):
        if r[k] is not None:
            r[k] = round(r[k], 3)
    r["judged"] = r["judged"] or 0
    r["scored"] = r["scored"] or 0
    r["with_unsupported"] = r["with_unsupported"] or 0
    return r
