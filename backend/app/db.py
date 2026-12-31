"""PostgreSQL access. All objects live in the private schema `wfi`."""
import logging
import time
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_dumps
from psycopg_pool import ConnectionPool
import json

from .config import settings

log = logging.getLogger("wfi.db")
SCHEMA = "wfi"
MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
_pool: ConnectionPool | None = None


def jsonable(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):   # numpy scalar
        return v.item()
    return v


set_json_dumps(lambda o: json.dumps(jsonable(o)))
J = Jsonb


def _configure(conn):
    conn.execute(f"SET search_path TO {SCHEMA}")


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings().database_url, min_size=1, max_size=settings().db_pool_size,
            # prepare_threshold=None keeps us compatible with Supabase's pooler.
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None,
                    "connect_timeout": 15},
            configure=_configure, check=ConnectionPool.check_connection, open=True, timeout=30,
            reconnect_timeout=30)
    return _pool


def close():
    global _pool
    if _pool:
        _pool.close()
        _pool = None


@contextmanager
def tx():
    """One transaction: everything commits, or nothing does."""
    with pool().connection() as conn, conn.transaction():
        yield conn


def q(sql: str, params=None, conn=None) -> list[dict]:
    if conn is not None:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []
    with pool().connection() as c:
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


def one(sql: str, params=None, conn=None) -> dict | None:
    rows = q(sql, params, conn)
    return rows[0] if rows else None


def audit(actor: str, action: str, target: str | None = None, detail: dict | None = None, conn=None):
    q("INSERT INTO audit_logs(actor,action,target,detail) VALUES (%s,%s,%s,%s)",
      (actor, action, target, J(detail or {})), conn)


def first_connection(wait_seconds: float = 20, attempts: int = 18):
    """Connect at start-up. After a password change, Supabase's pooler can refuse everyone for two
    minutes because the previous copy of the app kept using the old password; wait that out.
    A password that is really wrong fails at once, so we do not cause the block ourselves."""
    import psycopg
    for n in range(attempts):
        try:
            return psycopg.connect(settings().database_url, prepare_threshold=None, connect_timeout=15)
        except psycopg.OperationalError as e:
            text = str(e)
            if "password authentication failed" in text and "ECIRCUITBREAKER" not in text:
                raise RuntimeError("The database rejected the password in DATABASE_URL") from None
            if "ECIRCUITBREAKER" not in text or n == attempts - 1:
                raise
            log.warning("database logins are paused after earlier failures; trying again in %.0f s", wait_seconds)
            time.sleep(wait_seconds)


def migrate():
    """Apply every migration file once, in order."""
    with first_connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(724001)")
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        conn.execute(f"SET search_path TO {SCHEMA}")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations("
                     "name text PRIMARY KEY, applied_at timestamptz DEFAULT now())")
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name not in done:
                log.info("applying migration %s", f.name)
                conn.execute(f.read_text())
                conn.execute("INSERT INTO schema_migrations(name) VALUES (%s)", (f.name,))
