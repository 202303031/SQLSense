"""Edit sessions: change a copy of a datasource's tables, then commit or roll back (D40).

start()     copy every table of the datasource into `<schema>_work` (same names) and remember
            each table's current version. From then on, requests on that datasource run in a
            work scope (backend/db/isolation.py): reads, previews, the agent and confirmed
            statements see and change the copies only. Statements still get a preview and a
            confirmation, but no approval: nothing outside the copies changes.
commit()    for each table the session changed, stage its copy and build the usual re-upload
            change request (change report, approval if the session was risky or touched
            protected columns, versioned replace, undo). The session is `committing` until
            they are executed (then `committed`, copies dropped) or one is rejected, expires or
            goes stale (then `active` again, with the executed tables' new versions as base).
rollback()  drop the copies; nothing else changed. Idle sessions roll back by themselves
            after work_session.idle_hours.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.audit import log as audit
from backend.core.config import cfg
from backend.db.database import AsyncSessionLocal, engine
from backend.db.isolation import WorkScope, check_schema, ro_role, rw_role, work_schema, work_scope
from backend.db.models import ChangeRequest, TableEmbedding, User, WorkSession
from backend.safety import replace, versions
from backend.safety.errors import Conflict, Forbidden, NotFound

OPEN = ("active", "committing")
DONE_CR = ("executed", "undone")
FAILED_CR = ("rejected", "expired", "stale", "failed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def idle_limit() -> timedelta:
    return timedelta(hours=float(cfg("work_session", "idle_hours", default=12)))


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def out(ws: WorkSession | None) -> dict[str, Any] | None:
    if ws is None:
        return None
    return {"id": ws.id, "datasource_id": ws.datasource_id, "status": ws.status, "tables": ws.tables,
            "statements": ws.statements, "risky": ws.risky, "columns_touched": ws.columns_touched,
            "commit_change_request_ids": ws.commit_change_request_ids or [], "started_at": ws.started_at,
            "last_activity_at": ws.last_activity_at, "ended_at": ws.ended_at,
            "expires_at": ws.last_activity_at + idle_limit() if ws.status == "active" and ws.last_activity_at else None}


async def _drop_copies(schema: str, tables: list[str]) -> None:
    w = work_schema(schema)
    async with engine.begin() as conn:
        for t in tables:
            await conn.execute(text(f"DROP TABLE IF EXISTS {w}.{_q(t)}"))


async def _datasource_tables(s: AsyncSession, datasource_id: str) -> list[str]:
    rows = await s.execute(select(TableEmbedding.table_name).where(TableEmbedding.datasource_id == datasource_id))
    return sorted({r[0] for r in rows})


# ----------------------------------------------------------------------------- lookup

async def open_session(user: User, datasource_id: str) -> WorkSession | None:
    """The datasource's open session (active or committing), after expiring an idle one and
    bringing a committing one up to date with its change requests."""
    async with AsyncSessionLocal() as s:
        ws = (await s.execute(select(WorkSession).where(
            WorkSession.datasource_id == datasource_id, WorkSession.user_id == user.id,
            WorkSession.status.in_(OPEN)).with_for_update())).scalars().first()
        if ws is None:
            return None
        if ws.status == "active" and ws.last_activity_at < _now() - idle_limit():
            await _end(s, user, ws, "expired", None)
            await s.commit()
            return None
        if ws.status == "committing":
            await _refresh(s, user, ws)
        await s.commit()
        return ws if ws.status in OPEN else None


async def scope_for(user: User, datasource_id: str | None) -> WorkScope | None:
    """The work scope for a request on `datasource_id`: only while its session is active
    (a committing session's copies are frozen)."""
    if not datasource_id:
        return None
    ws = await open_session(user, datasource_id)
    return WorkScope(user.schema_name, ws.id) if ws and ws.status == "active" else None


@contextmanager
def scoped(scope: WorkScope | None) -> Iterator[None]:
    with work_scope(scope):
        yield


async def blocks_reupload(user: User, datasource_id: str) -> bool:
    return await open_session(user, datasource_id) is not None


# ----------------------------------------------------------------------------- start

async def start(user: User, datasource_id: str, ctx: dict | None = None) -> WorkSession:
    if user.role == "viewer":
        raise Forbidden("Your account can only read data (viewer)")
    if await open_session(user, datasource_id):
        raise Conflict("This datasource already has an open edit session")
    schema = check_schema(user.schema_name)
    w = work_schema(schema)
    async with AsyncSessionLocal() as s:
        tables = await _datasource_tables(s, datasource_id)
        if not tables:
            raise Conflict("This datasource has no tables to edit")
        total, base = 0, {}
        for t in tables:
            st = await versions.table_state(s, schema, t)
            if not st.exists:
                raise NotFound(f"Table {t} not found")
            total += st.row_count
            latest = await versions.latest_version(s, user.id, t)
            if latest is None:
                latest = await versions.record_version(s, user_id=user.id, schema=schema, table=t,
                                                       action="baseline", datasource_id=datasource_id, parent=None)
            base[t] = latest.id
        if total > versions.snapshot_limit():
            raise Conflict(f"The tables have {total:,} rows; edit sessions copy at most {versions.snapshot_limit():,}")
        await s.commit()

    async with engine.begin() as conn:  # the runtime owns the work schema; copies belong to the user's roles
        await conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {w}"))
        await conn.execute(text(f"REVOKE ALL ON SCHEMA {w} FROM PUBLIC"))
        await conn.execute(text(f"GRANT USAGE ON SCHEMA {w} TO {ro_role(schema)}, {rw_role(schema)}"))
        # A new owner needs CREATE on the schema; _rw gets it only for the hand-over, so user SQL
        # in the session cannot create tables there.
        await conn.execute(text(f"GRANT CREATE ON SCHEMA {w} TO {rw_role(schema)}"))
        for t in tables:
            await conn.execute(text(f"DROP TABLE IF EXISTS {w}.{_q(t)}"))  # left over from a crash
            await conn.execute(text(f"CREATE TABLE {w}.{_q(t)} (LIKE {schema}.{_q(t)} INCLUDING ALL)"))
            await conn.execute(text(f"INSERT INTO {w}.{_q(t)} SELECT * FROM {schema}.{_q(t)}"))
            await conn.execute(text(f"ALTER TABLE {w}.{_q(t)} OWNER TO {rw_role(schema)}"))
            await conn.execute(text(f"GRANT SELECT ON {w}.{_q(t)} TO {ro_role(schema)}"))
        await conn.execute(text(f"REVOKE CREATE ON SCHEMA {w} FROM {rw_role(schema)}"))

    ws = WorkSession(id=str(uuid.uuid4()), user_id=user.id, datasource_id=datasource_id, status="active",
                     tables=tables, base_versions=base, columns_touched={}, statements=0, risky=False,
                     started_at=_now(), last_activity_at=_now())
    async with AsyncSessionLocal() as s:
        s.add(ws)
        await audit.record(s, user_id=user.id, action_type="session_start", status="executed",
                           session_id=(ctx or {}).get("session_id"), datasource_id=datasource_id,
                           target_table=tables, plan_json={"work_session": ws.id, "rows": total})
        await s.commit()
    return ws


# ----------------------------------------------------------------------------- statements

async def record_statement(s: AsyncSession, ws: WorkSession, cr: ChangeRequest) -> None:
    """Called by the executor in the transaction that ran a statement on the copies."""
    touched = {t: dict(cols) for t, cols in (ws.columns_touched or {}).items()}
    table = cr.target_tables[0] if cr.target_tables else None
    if table:
        cols = touched.setdefault(table, {})
        for c in (cr.preview or {}).get("columns") or []:
            cols[c["name"]] = c["action"]
        if not cols:
            cols["*"] = cr.kind  # e.g. an index: the table changed, no column did
    ws.columns_touched = touched
    ws.statements = (ws.statements or 0) + 1
    ws.risky = bool(ws.risky or cr.statement_class in ("DANGEROUS", "DDL"))
    ws.last_activity_at = _now()


# ----------------------------------------------------------------------------- commit

async def commit(user: User, ws_id: str, ctx: dict | None = None) -> tuple[WorkSession, list[tuple[ChangeRequest, dict]]]:
    """Stage the changed copies as change requests. Holds the session row lock throughout, so two
    commit calls cannot both stage; a second call returns the first one's change requests."""
    async with AsyncSessionLocal() as lock:
        ws = await _load(lock, user, ws_id)  # FOR UPDATE until this transaction ends
        if ws.status == "committing":
            crs = list((await lock.execute(select(ChangeRequest).where(
                ChangeRequest.id.in_(ws.commit_change_request_ids or [])))).scalars())
            await lock.commit()
            return ws, [(cr, (cr.preview or {}).get("report") or {}) for cr in crs]
        if ws.status != "active":
            raise Conflict(f"The edit session is {ws.status}")
        changed = [t for t in ws.tables if (ws.columns_touched or {}).get(t)]
        if not changed:
            await _end(lock, user, ws, "committed", ctx)
            await lock.commit()
            return ws, []
        for t in changed:
            latest = await versions.latest_version(lock, user.id, t)
            if latest is None or latest.id != ws.base_versions.get(t):
                raise Conflict(f"{t} changed outside the session since it started; roll back and start again")

        w = work_schema(user.schema_name)
        made: list[tuple[ChangeRequest, dict]] = []
        try:
            for t in changed:
                cols = [c for c in ws.columns_touched[t] if c != "*"]
                made.append(await replace.preview_replace(
                    user, ws.datasource_id, t, None, "edit session", ctx, from_relation=f"{w}.{_q(t)}",
                    source={"kind": "edit_session", "session": ws.id},
                    work_session={"id": ws.id, "risky": ws.risky, "columns": cols}))
        except BaseException:
            async with AsyncSessionLocal() as s:
                for cr, _ in made:
                    cr = await s.get(ChangeRequest, cr.id)
                    await replace.discard(s, cr)
                    cr.status = "rejected"
                await s.commit()
            raise
        ws.status, ws.commit_change_request_ids = "committing", [cr.id for cr, _ in made]
        ws.last_activity_at = _now()
        await lock.commit()
        return ws, made


async def _refresh(s: AsyncSession, user: User, ws: WorkSession) -> None:
    """A committing session: done when every commit change ran; back to active (keeping what
    ran) when one of them was rejected, expired, went stale or failed."""
    crs = list((await s.execute(select(ChangeRequest).where(
        ChangeRequest.id.in_(ws.commit_change_request_ids or [])))).scalars())
    now = _now()
    for cr in crs:  # a preview nobody confirmed in time
        if cr.status == "previewed" and cr.expires_at < now:
            cr.status = "expired"
            await replace.discard(s, cr)
    if crs and all(cr.status in DONE_CR for cr in crs):
        await _end(s, user, ws, "committed", None)
        return
    if any(cr.status in FAILED_CR for cr in crs):
        base, touched = dict(ws.base_versions), dict(ws.columns_touched)
        for cr in crs:
            t = cr.target_tables[0]
            if cr.status in DONE_CR and cr.version_ids:
                base[t] = cr.version_ids[0]
                touched.pop(t, None)  # the original now equals the copy
            elif cr.status in ("previewed", "pending_approval"):
                cr.status = "rejected"
                await replace.discard(s, cr)
        ws.base_versions, ws.columns_touched = base, touched
        ws.status, ws.commit_change_request_ids, ws.last_activity_at = "active", None, now


# ----------------------------------------------------------------------------- rollback

async def rollback(user: User, ws_id: str, ctx: dict | None = None) -> WorkSession:
    async with AsyncSessionLocal() as s:
        ws = await _load(s, user, ws_id)
        if ws.status not in OPEN:
            raise Conflict(f"The edit session is {ws.status}")
        await _end(s, user, ws, "rolled_back", ctx)
        await s.commit()
        return ws


async def end_for_datasource(user: User, datasource_id: str) -> None:
    """Before a datasource is deleted: roll its open session back."""
    async with AsyncSessionLocal() as s:
        for ws in (await s.execute(select(WorkSession).where(
                WorkSession.datasource_id == datasource_id, WorkSession.status.in_(OPEN)))).scalars():
            await _end(s, user, ws, "rolled_back", None)
        await s.commit()


async def _end(s: AsyncSession, user: User, ws: WorkSession, status: str, ctx: dict | None) -> None:
    for cr in (await s.execute(select(ChangeRequest).where(
            ChangeRequest.id.in_(ws.commit_change_request_ids or []),
            ChangeRequest.status.in_(("previewed", "pending_approval"))))).scalars():
        cr.status = "rejected"
        if cr.approval_status == "pending":
            cr.approval_status = "withdrawn"
        await replace.discard(s, cr)
    await _drop_copies(user.schema_name, ws.tables)
    ws.status, ws.ended_at = status, _now()
    action = {"committed": "session_commit", "rolled_back": "session_rollback", "expired": "session_rollback"}[status]
    await audit.record(s, user_id=user.id, action_type=action, status=status, datasource_id=ws.datasource_id,
                       session_id=(ctx or {}).get("session_id"), target_table=ws.tables,
                       plan_json={"work_session": ws.id, "statements": ws.statements,
                                  "columns_touched": ws.columns_touched})


async def _load(s: AsyncSession, user: User, ws_id: str) -> WorkSession:
    ws = (await s.execute(select(WorkSession).where(WorkSession.id == ws_id, WorkSession.user_id == user.id)
                          .with_for_update())).scalars().first()
    if not ws:
        raise NotFound("Edit session not found")
    return ws
