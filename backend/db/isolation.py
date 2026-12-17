"""Per-user Postgres isolation.

Each user has a schema `u_<hex>` and two NOLOGIN roles:
  u_<hex>_ro  USAGE on the schema + SELECT on its tables     (reads, previews, EXPLAIN)
  u_<hex>_rw  owns the schema's tables, USAGE + CREATE        (confirmed writes and DDL)
Neither role has any privilege on another user's schema or on the app tables in `public`,
so isolation holds even if application code has a bug.

Who may switch to them (SET ROLE), set up by `provision_sql` and migration d1e2f3a4b5c6:
  sqlsense_app         the runtime: ADMIN on both, INHERIT + SET on _rw (it snapshots,
                       restores and adopts the user's tables), nothing usable on _ro
  sqlsense_sandbox_ro  SET only on _ro: every read of user SQL (backend/safety/sandbox.py)
  sqlsense_sandbox_rw  SET only on _rw: preview dry runs, always rolled back
The sandbox roles have no privileges of their own, so escaping SET ROLE there gains nothing.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import APP_ROLE, SANDBOX_RO_ROLE, SANDBOX_RW_ROLE, cfg

SCHEMA_RE = re.compile(r"^u_[0-9a-f]{32}$|^eval_[a-z0-9_]{1,40}$")
SNAPSHOT_SCHEMA = "sqlsense_snapshots"
# Serializes GRANTs on objects every user shares (the snapshot schema's ACL is one catalog row;
# two sessions granting on it at once fail with "tuple concurrently updated"). Held until commit.
SHARED_GRANT_LOCK = 0x5351_4C53_4752_4E54  # "SQLSGRNT"


def check_schema(schema_name: str) -> str:
    if not SCHEMA_RE.match(schema_name or ""):
        raise ValueError(f"Invalid user schema name: {schema_name!r}")
    return schema_name


# ----------------------------------------------------------------------------- edit sessions (D40)
# While a user works on a copy, the copies of a datasource's tables live in `<schema>_work`, and
# every sandbox transaction that runs in a work scope resolves names there first
# (search_path = <schema>_work, <schema>). The scope is a context variable, set by the API for
# requests on a datasource with an active edit session, and by the executor for statements
# confirmed in one.

def work_schema(schema_name: str) -> str:
    return f"{check_schema(schema_name)}_work"


def check_table_schema(name: str) -> str:
    """A user schema or its work schema (for quoting relations, never for role names)."""
    base = name[:-5] if name.endswith("_work") else name
    check_schema(base)
    return name


@dataclass(frozen=True)
class WorkScope:
    schema: str       # the user's schema whose copies are active
    session_id: str


_work_scope: ContextVar[WorkScope | None] = ContextVar("sqlsense_work_scope", default=None)


@contextmanager
def work_scope(scope: WorkScope | None) -> Iterator[None]:
    token = _work_scope.set(scope)
    try:
        yield
    finally:
        _work_scope.reset(token)


def current_work(schema_name: str | None = None) -> WorkScope | None:
    """The active work scope (for `schema_name`, if given), or None."""
    scope = _work_scope.get()
    return scope if scope and (schema_name is None or scope.schema == schema_name) else None


def search_path(schema_name: str) -> str:
    return f"{work_schema(schema_name)}, {check_schema(schema_name)}" if current_work(schema_name) else check_schema(schema_name)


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
        *membership_sql(schema_name),
        f"REVOKE ALL ON SCHEMA {s} FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA {s} TO {ro}",
        f"GRANT USAGE, CREATE ON SCHEMA {s} TO {rw}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT SELECT ON TABLES TO {ro}",
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {rw} IN SCHEMA {s} GRANT SELECT ON TABLES TO {ro}",
        f"SELECT pg_advisory_xact_lock({SHARED_GRANT_LOCK})",
        # Name lookup only: a snapshot or staged upload is readable only by its owner's _ro role,
        # which gets SELECT on it when it is created (backend/safety/versions.py, replace.py).
        f"""DO $$ BEGIN IF EXISTS (SELECT FROM pg_namespace WHERE nspname = '{SNAPSHOT_SCHEMA}')
              THEN GRANT USAGE ON SCHEMA {SNAPSHOT_SCHEMA} TO {ro}; END IF; END $$""",
        f"""DO $$ DECLARE r record; BEGIN
              FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = '{s}' LOOP
                EXECUTE format('ALTER TABLE %I.%I OWNER TO %I', '{s}', r.tablename, '{rw}');
                EXECUTE format('GRANT SELECT ON %I.%I TO %I', '{s}', r.tablename, '{ro}');
              END LOOP; END $$""",
    ]


def membership_sql(schema_name: str) -> list[str]:
    """Who may switch to the user's roles (see the module docstring). Each grant only runs if
    the grantee exists, so older migrations that call provision_sql keep working."""
    ro, rw = ro_role(schema_name), rw_role(schema_name)

    def if_role(role: str, body: str) -> str:
        return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {body} END IF; END $$"

    def admin(target: str, usable: bool) -> str:
        # A role sqlsense_app created already has ADMIN on it (and may not grant that to itself).
        opts = "TRUE" if usable else "FALSE"
        return (f"IF NOT EXISTS (SELECT FROM pg_auth_members WHERE roleid = '{target}'::regrole "
                f"AND member = '{APP_ROLE}'::regrole AND admin_option) THEN "
                f"GRANT {target} TO {APP_ROLE} WITH ADMIN TRUE, INHERIT {opts}, SET {opts}; END IF;")

    return [
        if_role(APP_ROLE, admin(ro, usable=False) + " " + admin(rw, usable=True)
                + f" GRANT {rw} TO {APP_ROLE} WITH INHERIT TRUE, SET TRUE;"),
        if_role(SANDBOX_RO_ROLE, f"GRANT {ro} TO {SANDBOX_RO_ROLE} WITH INHERIT FALSE, SET TRUE;"),
        if_role(SANDBOX_RW_ROLE, f"GRANT {rw} TO {SANDBOX_RW_ROLE} WITH INHERIT FALSE, SET TRUE;"),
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
    await session.execute(text(f"SET LOCAL search_path = {search_path(schema_name)}"))
    await session.execute(text(f"SET LOCAL statement_timeout = '{int(timeout_s)}s'"))
    await session.execute(text(f"SET LOCAL work_mem = '{work_mem}'"))  # per-sort/hash memory cap


async def reset_scope(session: AsyncSession) -> None:
    await session.execute(text("RESET ROLE"))
    await session.execute(text("SET LOCAL search_path = public"))

