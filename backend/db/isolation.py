"""Per-user Postgres isolation.

Each user has a schema `u_<hex>` and two NOLOGIN roles:
  u_<hex>_ro  USAGE on the schema + SELECT on its tables     (reads, previews, EXPLAIN)
  u_<hex>_rw  owns the schema's tables, USAGE + CREATE        (confirmed writes and DDL)
Neither role has any privilege on another user's schema or on the app tables in `public`,
so isolation holds even if application code has a bug. The app connects as `app_owner`
and switches with SET LOCAL ROLE inside each transaction.
"""
from __future__ import annotations

import re
from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import cfg
from .database import AsyncSessionLocal

SCHEMA_RE = re.compile(r"^u_[0-9a-f]{32}$|^eval_[a-z0-9_]{1,40}$")
SNAPSHOT_SCHEMA = "sqlsense_snapshots"


def check_schema(schema_name: str) -> str:
    if not SCHEMA_RE.match(schema_name or ""):
        raise ValueError(f"Invalid user schema name: {schema_name!r}")
    return schema_name


def ro_role(schema_name: str) -> str:
    return f"{check_schema(schema_name)}_ro"


def rw_role(schema_name: str) -> str:
    return f"{check_schema(schema_name)}_rw"


def provision_sql(schema_name: str) -> list[str]:
    """Idempotent statements that create/repair a user's schema, roles and grants."""
    s, ro, rw = check_schema(schema_name), ro_role(schema_name), rw_role(schema_name)

    def ensure_role(r: str) -> str:
        return (f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{r}') "
                f"THEN CREATE ROLE {r} NOLOGIN; END IF; END $$")

    return [
        f"CREATE SCHEMA IF NOT EXISTS {s}",
        ensure_role(ro),
        ensure_role(rw),
        f"REVOKE ALL ON SCHEMA {s} FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA {s} TO {ro}",
        f"GRANT USAGE, CREATE ON SCHEMA {s} TO {rw}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT SELECT ON TABLES TO {ro}",
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {rw} IN SCHEMA {s} GRANT SELECT ON TABLES TO {ro}",
        # Name lookup only: no table in the snapshot schema is readable without a SELECT grant,
        # which change reports give one snapshot at a time inside a rolled-back transaction.
        f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_namespace WHERE nspname = '{SNAPSHOT_SCHEMA}')
              THEN GRANT USAGE ON SCHEMA {SNAPSHOT_SCHEMA} TO {ro}; END IF; END $$""",
        f"""DO $$ DECLARE r record; BEGIN
              FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = '{s}' LOOP
                EXECUTE format('ALTER TABLE %I.%I OWNER TO %I', '{s}', r.tablename, '{rw}');
                EXECUTE format('GRANT SELECT ON %I.%I TO %I', '{s}', r.tablename, '{ro}');
              END LOOP; END $$""",
    ]


async def provision_user_schema(session: AsyncSession, schema_name: str) -> None:
    for stmt in provision_sql(schema_name):
        await session.execute(text(stmt))


async def adopt_table(session: AsyncSession, schema_name: str, table: str) -> None:
    """Hand a table the app created (e.g. on upload) to the user's roles."""
    if not re.match(r"^[a-z_][a-z0-9_]{0,62}$", table):
        raise ValueError(f"Invalid table name: {table!r}")
    await session.execute(text(f'ALTER TABLE {check_schema(schema_name)}."{table}" OWNER TO {rw_role(schema_name)}'))
    await session.execute(text(f'GRANT SELECT ON {schema_name}."{table}" TO {ro_role(schema_name)}'))


async def set_user_scope(session: AsyncSession, schema_name: str, mode: Literal["ro", "rw"] = "ro",
                         timeout_s: int | None = None) -> None:
    """Switch the current transaction to the user's role, search_path and limits."""
    role = ro_role(schema_name) if mode == "ro" else rw_role(schema_name)
    timeout_s = timeout_s or int(cfg("agent", "query_timeout_seconds", default=10))
    work_mem = re.sub(r"[^0-9A-Za-z]", "", str(cfg("safety", "work_mem", default="64MB")))
    await session.execute(text(f"SET LOCAL ROLE {role}"))
    await session.execute(text(f"SET LOCAL search_path = {check_schema(schema_name)}"))
    await session.execute(text(f"SET LOCAL statement_timeout = '{int(timeout_s)}s'"))
    await session.execute(text(f"SET LOCAL work_mem = '{work_mem}'"))  # per-sort/hash memory cap


async def reset_scope(session: AsyncSession) -> None:
    await session.execute(text("RESET ROLE"))
    await session.execute(text("SET LOCAL search_path = public"))


@asynccontextmanager
async def user_session(schema_name: str, mode: Literal["ro", "rw"] = "ro",
                       timeout_s: int | None = None) -> AsyncIterator[AsyncSession]:
    """A session whose transaction runs as the user's role. Rolled back unless committed."""
    async with AsyncSessionLocal() as session:
        await set_user_scope(session, schema_name, mode, timeout_s)
        try:
            yield session
        finally:
            if session.in_transaction():
                await session.rollback()


async def get_isolated_session(schema_name: str) -> AsyncSession:
    """Back-compat helper: a read-only scoped session; the caller must close it."""
    session = AsyncSessionLocal()
    try:
        await set_user_scope(session, schema_name, "ro")
        return session
    except Exception:
        await session.close()
        raise
