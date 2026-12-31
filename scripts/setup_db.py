"""Create the Postgres database for the SQL tool and the app's own login role.

    python3 scripts/setup_db.py                       # admin URL from ADMIN_DATABASE_URL, default below
    python3 scripts/setup_db.py --admin-url postgresql://postgres:postgres@localhost:5432/postgres
    python3 scripts/setup_db.py --sqlite              # only build the SQLite fallback (data/bank.sqlite)

Steps: create database `ragbank` (if missing), load ../synthetic-rbi/sql/schema.sql and load.sql
with psql (schema `bank`, row-level security on every tenant table, role app_reader with SELECT
only), then create the login role the app uses:

    rag_app  LOGIN  NOSUPERUSER NOBYPASSRLS  member of app_reader  default_transaction_read_only

and print the DATABASE_URL to put in .env. The app refuses to run SQL as a superuser or a
BYPASSRLS role, because those ignore row-level security.
"""
from __future__ import annotations
import argparse, os, re, shutil, subprocess, sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402

SQL_DIR = settings.directory_dir.parent


_COPY = re.compile(r"^\\copy\s+(\w+)\s*\(([^)]*)\)\s+FROM\s+'([^']+)'\s+CSV\s+HEADER\s*;?\s*$", re.I)


def load_without_psql(db_url: str):
    """Run schema.sql, then load.sql, in one connection. load.sql's `\\copy t (cols) FROM 'f' CSV HEADER`
    lines become COPY ... FROM STDIN fed from the CSV; every other line is plain SQL."""
    import psycopg
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
        buf: list[str] = []

        def flush():
            sql = "\n".join(buf).strip()
            buf.clear()
            if sql and not all(x.strip().startswith("--") for x in sql.splitlines() if x.strip()):
                c.execute(sql)
        for line in (SQL_DIR / "load.sql").read_text(encoding="utf-8").splitlines():
            m = _COPY.match(line.strip())
            if m:
                flush()
                table, cols, path = m.groups()
                with c.cursor() as cur, cur.copy(f"COPY {table} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)") as cp, \
                        open(SQL_DIR / path, "rb") as f:
                    while chunk := f.read(1 << 16):
                        cp.write(chunk)
            elif line.strip().startswith("\\"):
                raise SystemExit(f"load.sql has a psql command this loader doesn't know: {line.strip()[:60]}")
            else:
                buf.append(line)
                if line.rstrip().endswith(";"):
                    flush()
        flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--admin-url", default=os.getenv("ADMIN_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres"))
    ap.add_argument("--db", default="ragbank")
    ap.add_argument("--app-user", default="rag_app")
    ap.add_argument("--app-password", default=os.getenv("RAG_APP_DB_PASSWORD", "rag_app_local_only"))
    ap.add_argument("--sqlite", action="store_true", help="only build data/bank.sqlite")
    ap.add_argument("--no-psql", action="store_true", help="load schema.sql and load.sql with psycopg even if psql is installed")
    a = ap.parse_args()
    from app.agent import sql_tool
    if a.sqlite:
        print(sql_tool.build_sqlite())
        return
    import psycopg
    with psycopg.connect(a.admin_url, autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (a.db,)).fetchone():
            c.execute(f'CREATE DATABASE "{a.db}"')
            print("created database", a.db)
    u = urlparse(a.admin_url)
    db_url = urlunparse(u._replace(path=f"/{a.db}"))
    if shutil.which("psql") and not a.no_psql:
        subprocess.run(["psql", db_url, "-v", "ON_ERROR_STOP=1", "-q", "-f", "schema.sql", "-f", "load.sql"],
                       cwd=SQL_DIR, check=True)
    else:  # phase 7: no psql on the PATH (Windows, the Docker image): load the same files with psycopg
        load_without_psql(db_url)
    with psycopg.connect(db_url, autocommit=True) as c:
        exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (a.app_user,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        c.execute(f'{verb} ROLE "{a.app_user}" LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD %s'
                  .replace("%s", "'" + a.app_password.replace("'", "''") + "'"))
        c.execute(f'GRANT app_reader TO "{a.app_user}"')
        c.execute(f'GRANT CONNECT ON DATABASE "{a.db}" TO "{a.app_user}"')
        c.execute(f'ALTER ROLE "{a.app_user}" SET default_transaction_read_only = on')
        c.execute(f'ALTER ROLE "{a.app_user}" SET search_path = bank')
    app_url = urlunparse(u._replace(netloc=f"{a.app_user}:{a.app_password}@{u.hostname}:{u.port or 5432}",
                                    path=f"/{a.db}"))
    print("loaded; put this in .env:\nDATABASE_URL=" + app_url)


if __name__ == "__main__":
    main()
