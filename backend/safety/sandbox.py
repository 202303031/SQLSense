"""Where user SQL runs: login roles that Postgres itself confines.

Every read of user or LLM SQL (direct reads, the agent's EXPLAIN and execute, datasource
previews, change-report comparisons, preview samples) runs on a `sqlsense_sandbox_ro`
connection, and every preview dry run on `sqlsense_sandbox_rw`. Inside the transaction the
connection switches to the user's `u_<hex>_ro` / `_rw` role. The sandbox roles themselves have
no privileges, and the database gives them (migration d1e2f3a4b5c6):

  default_transaction_read_only = on   (ro)        statement_timeout     60 s ceiling
  lock_timeout                  5 s                idle_in_transaction   60 s
  temp_file_limit               1 GB (superuser-only setting: user SQL cannot raise it)
  work_mem                      64 MB              CONNECTION LIMIT      20

so leaving the user's role (RESET ROLE, a classifier miss) lands in a role that can read nothing.
On top of that this module:
  - caps the per-transaction timeout at that ceiling,
  - only lets reads name the user's own tables (`check_tables`), which keeps catalog views
    such as pg_tables or pg_stat_activity (other users' table names) out of reach,
  - streams results through a server-side cursor and stops at the row limit or
    `sandbox.max_result_bytes`, so the API never holds more than that (Postgres stops
    executing when the cursor closes),
  - lets each user run at most `sandbox.max_concurrent_per_user` sandbox transactions (429).
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Iterable, Iterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import cfg
from backend.db.database import SandboxRoSession, SandboxRwSession
from backend.db.isolation import check_schema, current_work, set_user_scope, work_schema
from backend.safety.classifier import Classification, referenced_tables
from backend.safety.errors import SafetyError, TooBusy

# The statement_timeout the migration gives both sandbox roles; a transaction may ask for less.
TIMEOUT_CEILING_S = 60
FETCH_BATCH = 500

_running: dict[str, int] = defaultdict(int)


def user_sql(sql: str):
    """text() for arbitrary SQL: escape ':' so SQLAlchemy doesn't read ':word' as a bind param."""
    return text(sql.replace(":", "\\:"))


def _timeout(timeout_s: int | None) -> int:
    wanted = int(timeout_s or cfg("agent", "query_timeout_seconds", default=10))
    return max(1, min(wanted, TIMEOUT_CEILING_S))


@contextmanager
def _slot(schema: str) -> Iterator[None]:
    """Per-user concurrency cap. No await between check and increment, so no race in asyncio."""
    limit = int(cfg("sandbox", "max_concurrent_per_user", default=2))
    if _running[schema] >= limit:
        raise TooBusy(f"You already have {limit} queries running; wait for one to finish and try again")
    _running[schema] += 1
    try:
        yield
    finally:
        _running[schema] -= 1
        if _running[schema] <= 0:
            del _running[schema]


@asynccontextmanager
async def ro_session(schema: str, timeout_s: int | None = None) -> AsyncIterator[AsyncSession]:
    """A read-only transaction as the user's `_ro` role on a sandbox connection. Never commits."""
    check_schema(schema)
    with _slot(schema):
        async with SandboxRoSession() as s:
            try:
                await s.execute(text("SET TRANSACTION READ ONLY"))  # also the role's default
                await set_user_scope(s, schema, "ro", timeout_s=_timeout(timeout_s))
                yield s
            finally:
                await s.rollback()


@asynccontextmanager
async def dryrun_session(schema: str, timeout_s: int | None = None) -> AsyncIterator[AsyncSession]:
    """A transaction as the user's `_rw` role on a sandbox connection, always rolled back."""
    check_schema(schema)
    with _slot(schema):
        async with SandboxRwSession() as s:
            try:
                await set_user_scope(s, schema, "rw", timeout_s=_timeout(timeout_s))
                yield s
            finally:
                await s.rollback()


# ----------------------------------------------------------------------------- table allowlist

async def owned_tables(s: AsyncSession, schema: str) -> set[str]:
    """The user's tables; in an edit session also the working copies (same names, D40)."""
    names = [schema, work_schema(schema)] if current_work(schema) else [schema]
    rows = await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = ANY(:s)"), {"s": names})
    return {r[0] for r in rows}


def assert_own_tables(names: Iterable[str], owned: set[str]) -> None:
    """Every relation must be one of the user's tables. A `pg_` name never is: with pg_catalog
    first on the search path it would resolve to the catalog even if the user had such a table."""
    unknown = sorted({n for n in names if n not in owned or n.lower().startswith("pg_")})
    if unknown:
        raise SafetyError(f"Unknown table(s): {', '.join(unknown)}. Only your own tables can be queried")


async def check_tables(s: AsyncSession, schema: str, c: Classification, exclude: Iterable[str] = ()) -> None:
    """Reject the statement unless every table it names is one of the user's own."""
    import sqlglot

    names = set(referenced_tables(sqlglot.parse_one(c.sql, read="postgres"))) - set(exclude)
    if names:
        assert_own_tables(names, await owned_tables(s, schema))


# ----------------------------------------------------------------------------- streaming reads

@dataclass
class Rows:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool               # rows or cell contents were cut
    truncated_reason: str | None  # "row_limit" | "max_result_bytes" | "max_cell_chars"
    truncated_cells: int = 0


def _size(v: Any) -> int:
    if v is None:
        return 1
    if isinstance(v, (str, bytes, bytearray, memoryview)):
        return len(v)
    if isinstance(v, (bool, int, float)):
        return 8
    return len(str(v))


async def stream_rows(s: AsyncSession, sql: str, row_limit: int) -> Rows:
    """Run `sql` through a server-side cursor and keep at most `row_limit` rows and about
    `sandbox.max_result_bytes` (counted as received, before cells are shortened)."""
    max_bytes = int(cfg("sandbox", "max_result_bytes", default=20 * 1024 * 1024))
    max_cell = int(cfg("sandbox", "max_cell_chars", default=10_000))
    result = await s.stream(user_sql(sql))
    rows: list[list[Any]] = []
    size, reason, cut = 0, None, 0
    try:
        columns = list(result.keys())
        async for batch in result.partitions(min(FETCH_BATCH, row_limit + 1)):
            for r in batch:
                if len(rows) >= row_limit:
                    reason = "row_limit"
                    break
                values = []
                for v in r:
                    size += _size(v)
                    if isinstance(v, str) and len(v) > max_cell:
                        v, cut = v[:max_cell] + "…", cut + 1
                    values.append(v)
                if size > max_bytes:
                    reason = "max_result_bytes"
                    break
                rows.append(values)
            if reason:
                break
    finally:
        await result.close()  # closes the cursor: Postgres stops producing rows
    if reason is None and cut:
        reason = "max_cell_chars"
    return Rows(columns, rows, reason is not None, reason, cut)


async def run_read(schema: str, sql: str, row_limit: int, timeout_s: int | None = None,
                   check: Classification | None = None) -> Rows:
    """The one way user SQL is read. `check`: also enforce the table allowlist (pass the
    classification whenever the SQL came from a user or the LLM)."""
    async with ro_session(schema, timeout_s) as s:
        if check is not None:
            await check_tables(s, schema, check)
        return await stream_rows(s, sql, row_limit)
