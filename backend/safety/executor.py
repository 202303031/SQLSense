"""The only path by which user or LLM SQL touches user data.

read()     READ statements: on a sandbox connection as the user's read-only role, own tables
           only, streamed with row/byte caps (backend/safety/sandbox.py).
preview()  anything that mutates: dry-run on a sandbox connection as the user's read-write
           role, rolled back, to count affected rows; stores a ChangeRequest to confirm.
execute()  a confirmed ChangeRequest: snapshot -> run as the user's read-write role -> new
           table version, all in one transaction on the runtime connection (rolled back on
           any error; see DECISIONS D27 for why this one path is not on the sandbox).
undo()     restore the version a change superseded (only the newest change per table).
"""
from __future__ import annotations

import hashlib
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import sqlglot
import sqlglot.expressions as exp
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.audit import log as audit
from backend.core.config import cfg
from backend.db.database import AsyncSessionLocal
from backend.db.isolation import WorkScope, current_work, reset_scope, rw_role, set_user_scope, work_schema, work_scope
from backend.db.models import ChangeRequest, ProtectedColumn, TableVersion, User, WorkSession
from backend.safety import impact, replace, sandbox, versions
from backend.safety.classifier import Classification, StatementClass, classify, referenced_tables
from backend.safety.errors import Conflict, Forbidden, Gone, NotFound, SafetyError, TooBusy  # noqa: F401 (re-exported)
from backend.safety.policy import DML_KINDS, approval_reasons, can_approve, decide
from backend.safety.sandbox import user_sql  # noqa: F401 (re-exported)

log = logging.getLogger("sqlsense.security")

INVERSE_SQL_KINDS = {"create_index", "drop_index", "analyze"}
CREATE_KINDS = {"create_table", "select_into"}
PREVIEW_TTL = timedelta(minutes=15)
SAMPLE_ROWS = 10


class IdentityChanged(RuntimeError):
    """A confirmed statement left the session as someone other than the user's _rw role."""


def sql_hash(sql: str) -> str:
    return hashlib.sha256(sql.encode()).hexdigest()


def _err(e: Exception) -> str:
    return str(getattr(e, "orig", None) or e).strip().splitlines()[0][:500]


@dataclass
class ReadResult:
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: int
    sql: str
    truncated_reason: str | None = None


@dataclass
class PreviewResult:
    change_request_id: str
    classification: Classification
    confirmation: str
    affected_rows: int
    table_rows: dict[str, int]
    sample_before: dict[str, Any] | None
    undo_available: bool
    warnings: list[str] = field(default_factory=list)
    expires_at: datetime | None = None
    columns: list[dict[str, Any]] = field(default_factory=list)  # impact.ColumnImpact.to_json()
    sample_after: dict[str, list[Any]] | None = None             # UPDATE: new value per sampled row, by column
    approval_reasons: list[str] = field(default_factory=list)    # non-empty: an approver must approve (D38)


# ----------------------------------------------------------------------------- reads

async def read(user: User, sql: str, row_limit: int | None = None, ctx: dict | None = None) -> ReadResult:
    ctx = ctx or {}
    c = classify(sql)
    base = dict(user_id=user.id, action_type=ctx.get("action_type", "sql_read"), session_id=ctx.get("session_id"),
                datasource_id=ctx.get("datasource_id"), original_nl_request=ctx.get("nl_request"),
                generated_sql=ctx.get("generated_sql") or sql, statement_class=c.statement_class.value,
                target_table=c.read_tables)
    if c.statement_class == StatementClass.REJECTED:  # e.g. a function outside the allowlist: say which
        await audit.record(**base, status="failed", error="; ".join(c.reasons)[:500])
        raise SafetyError("; ".join(c.reasons))
    if c.statement_class != StatementClass.READ:
        await audit.record(**base, status="failed", error="Not a read-only query")
        raise SafetyError(f"Not a read-only query ({c.statement_class.value}): use preview + confirm")
    limit = row_limit or int(cfg("agent", "row_limit", default=1000))
    start = time.monotonic()
    try:
        out = await sandbox.run_read(user.schema_name, c.sql, limit, check=c)
    except Exception as e:
        await audit.record(**base, final_sql_executed=c.sql, status="failed", error=_err(e),
                           duration_ms=int((time.monotonic() - start) * 1000))
        if isinstance(e, SafetyError):
            raise
        raise SafetyError(_err(e)) from e
    ms = int((time.monotonic() - start) * 1000)
    await audit.record(**base, final_sql_executed=c.sql, status="executed", rows_affected=len(out.rows), duration_ms=ms)
    return ReadResult(out.columns, out.rows, len(out.rows), out.truncated, ms, c.sql, out.truncated_reason)


# ----------------------------------------------------------------------------- preview

async def _owned_tables(s: AsyncSession, user: User) -> set[str]:
    return await sandbox.owned_tables(s, user.schema_name)


async def _index_table(s: AsyncSession, schema: str, index: str) -> str | None:
    return (await s.execute(text("SELECT tablename FROM pg_indexes WHERE schemaname = :s AND indexname = :i"),
                            {"s": schema, "i": index})).scalar()


def _inverse_sql(c: Classification, index_def: str | None) -> str | None:
    if c.kind == "create_index":
        name = sqlglot_index_name(c.sql)
        return f'DROP INDEX IF EXISTS "{name}"' if name else None
    if c.kind == "drop_index":
        return index_def
    return None  # analyze: nothing to undo


def sqlglot_index_name(sql: str) -> str | None:
    node = sqlglot.parse_one(sql, read="postgres")
    return node.this.name if isinstance(node, exp.Create) and isinstance(node.this, exp.Index) else None


async def _preview(user: User, sql: str, datasource_id: str | None, ctx: dict) -> PreviewResult:
    c = classify(sql)
    pol = decide(c, user.role)
    if not pol.allowed:
        raise Forbidden(pol.reason or "Not allowed") if c.statement_class != StatementClass.REJECTED else SafetyError(pol.reason)
    if not pol.needs_preview:
        raise SafetyError("Read-only queries run directly; no preview needed")

    warnings = list(c.reasons)
    schema = user.schema_name
    # Look-ups on the runtime connection, closed before the dry run: a transaction left open
    # here would hold locks the dry run (another connection) then waits for.
    async with AsyncSessionLocal() as s:
        owned = await _owned_tables(s, user)
        index_def = None
        targets = list(c.target_tables)
        if c.kind == "drop_index":
            table = await _index_table(s, schema, targets[0]) if targets else None
            if not table:
                raise NotFound(f"Index {targets[0] if targets else '?'} not found")
            index_def = (await s.execute(text(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = :s AND indexname = :i"),
                {"s": schema, "i": targets[0]})).scalar()
            targets = [table]
        for t in targets:
            if c.kind in CREATE_KINDS:
                if t in owned:
                    raise Conflict(f"Table {t} already exists")
            elif t not in owned:
                raise NotFound(f"Table {t} not found")

        states = {t: await _table_state(s, schema, t) for t in targets if t in owned}
        table_rows = {t: st.row_count for t, st in states.items()}
        protected = await protected_columns(s, user.id, targets[0]) if targets else set()
        await s.rollback()
    first = states.get(targets[0]) if targets else None
    impacts = impact.columns_of(c, [col["name"] for col in (first.columns or [])] if first else [])

    # Every other table the statement names must be the user's own too.
    not_tables = set(c.target_tables) if c.kind in CREATE_KINDS | {"drop_index"} else set()
    sandbox.assert_own_tables(set(referenced_tables(sqlglot.parse_one(c.sql, read="postgres"))) - not_tables, owned)

    sample = None
    if c.kind == "update" and targets and impact.is_plain_update(sqlglot.parse_one(c.sql, read="postgres")):
        pass  # sampled with the new values after the dry run (impact.measure)
    elif c.kind in ("update", "delete") and c.where_sql and targets:
        try:
            async with sandbox.ro_session(schema) as ss:
                r = await ss.execute(user_sql(f'SELECT * FROM "{targets[0]}" WHERE {c.where_sql} LIMIT {SAMPLE_ROWS}'))
                sample = {"columns": list(r.keys()), "rows": [list(x) for x in r.fetchall()]}
        except TooBusy:
            raise
        except Exception:
            sample = None

    # Dry run: execute for real as the user's read-write role on a sandbox connection, roll back.
    try:
        async with sandbox.dryrun_session(schema) as ds:
            result = await ds.execute(user_sql(c.sql))
            affected = max(int(result.rowcount or 0), 0)
    except SafetyError:
        raise
    except Exception as e:
        raise SafetyError(f"Dry run failed: {_err(e)}") from e

    if c.kind in ("drop_table", "truncate"):
        affected = sum(table_rows.values())

    # Which columns change and how; for a plain UPDATE also the new value of each sampled row.
    sample_after = None
    if impacts and targets:
        try:
            async with sandbox.ro_session(schema) as ss:
                measured = await impact.measure(ss, c, impacts, targets[0], affected, SAMPLE_ROWS)
            if measured is not None:
                sample = {"columns": measured["columns"], "rows": measured["rows"]}
                sample_after = measured["after"]
        except TooBusy:
            raise
        except Exception as e:  # noqa: BLE001 - the column names are still shown without the counts
            log.info("column impact not measured: %s", _err(e))
    columns = [i.to_json() for i in impacts]
    if c.kind in ("update", "delete") and targets and affected and affected == table_rows.get(targets[0]):
        warnings.append(f"This changes every row in {targets[0]} ({affected})")
        c.statement_class = StatementClass.DANGEROUS
        pol = decide(c, user.role)

    ws = current_work(schema)
    if ws:
        # In an edit session only the working copy changes: no approval now (the commit gets one)
        # and no undo of single statements (roll the session back instead). D40.
        undo_available, reasons = False, []
        warnings.append("Edit session: this changes the working copy; the original changes only when you commit")
    else:
        if c.kind in INVERSE_SQL_KINDS:
            undo_available = c.kind == "analyze" or _inverse_sql(c, index_def) is not None
        else:
            undo_available = all(n <= versions.snapshot_limit() for n in table_rows.values())
            if not undo_available:
                warnings.append(f"Table is larger than {versions.snapshot_limit():,} rows: this change cannot be undone")
                pol.confirmation = "type_table_name"
        # After the class may have become DANGEROUS above (every row changes).
        reasons = approval_reasons(c.statement_class.value, user.role, columns, protected)

    cr = ChangeRequest(
        id=str(uuid.uuid4()), user_id=user.id, datasource_id=datasource_id, sql=c.sql, sql_hash=sql_hash(c.sql),
        statement_class=c.statement_class.value, kind=c.kind, target_tables=targets,
        preview={"affected_rows": affected, "table_rows": table_rows, "sample_before": sample,
                 "sample_after": sample_after, "columns": columns,
                 "undo_available": undo_available, "warnings": warnings,
                 "inverse_sql": _inverse_sql(c, index_def) if c.kind in INVERSE_SQL_KINDS else None,
                 **({"work_session_id": ws.session_id} if ws else {})},
        confirm_phrase=targets[0] if pol.confirmation == "type_table_name" and targets else None,
        status="previewed", expires_at=datetime.now(timezone.utc) + PREVIEW_TTL,
        approval_status="required" if reasons else "not_required", approval_reasons=reasons or None,
    )
    async with AsyncSessionLocal() as s:
        s.add(cr)
        await audit.record(s, user_id=user.id, action_type="preview", session_id=ctx.get("session_id"),
                           datasource_id=datasource_id, change_request_id=cr.id,
                           original_nl_request=ctx.get("nl_request"), generated_sql=ctx.get("generated_sql") or sql,
                           final_sql_executed=None, statement_class=c.statement_class.value, target_table=targets,
                           rows_affected=affected, status="previewed", affected_columns=audit_columns(columns))
        await s.commit()
    return PreviewResult(cr.id, c, pol.confirmation, affected, table_rows, sample, undo_available, warnings, cr.expires_at,
                         columns, sample_after, reasons)


async def _table_state(s: AsyncSession, schema: str, table: str) -> versions.TableState:
    """In an edit session, the working copy's state (D40)."""
    if current_work(schema):
        st = await versions.table_state(s, work_schema(schema), table)
        if st.exists:
            return st
    return await versions.table_state(s, schema, table)


async def protected_columns(s: AsyncSession, owner_id: str, table: str) -> set[str]:
    rows = await s.execute(select(ProtectedColumn.column_name).where(
        ProtectedColumn.owner_user_id == owner_id, ProtectedColumn.table_name == table))
    return set(rows.scalars())


async def preview(user: User, sql: str, datasource_id: str | None, ctx: dict | None = None) -> PreviewResult:
    ctx = ctx or {}
    try:
        return await _preview(user, sql, datasource_id, ctx)
    except SafetyError as e:
        c = classify(sql)
        await audit.record(user_id=user.id, action_type="preview", session_id=ctx.get("session_id"),
                           datasource_id=datasource_id, original_nl_request=ctx.get("nl_request"),
                           generated_sql=ctx.get("generated_sql") or sql, statement_class=c.statement_class.value,
                           target_table=c.target_tables, status="failed", error=str(e))
        raise


def audit_columns(columns: list[dict] | None) -> list[dict] | None:
    """The audit log keeps which columns and how ({name, action, rows_changed?}), not the samples."""
    if not columns:
        return None
    keep = ("name", "action", "new_name", "new_type", "rows_changed", "nulls_added")
    return [{k: c[k] for k in keep if k in c} for c in columns]


def _cr_audit(cr: ChangeRequest, ctx: dict | None) -> dict:
    ctx = ctx or {}
    return dict(user_id=cr.user_id, session_id=ctx.get("session_id"), datasource_id=cr.datasource_id,
                change_request_id=cr.id, original_nl_request=ctx.get("nl_request"),
                generated_sql=ctx.get("generated_sql") or cr.sql, statement_class=cr.statement_class,
                target_table=cr.target_tables, affected_columns=audit_columns((cr.preview or {}).get("columns")))


# ----------------------------------------------------------------------------- execute

def _version_action(kind: str) -> str:
    return "reupload" if kind == replace.KIND else "write" if kind in DML_KINDS else "ddl"


async def _load_cr(s: AsyncSession, user: User, cr_id: str) -> ChangeRequest:
    cr = (await s.execute(select(ChangeRequest).where(ChangeRequest.id == cr_id, ChangeRequest.user_id == user.id)
                          .with_for_update())).scalars().first()
    if not cr:  # also the answer for another user's change request: never reveal it exists
        raise NotFound("Change request not found")
    return cr


async def reject(user: User, cr_id: str, ctx: dict | None = None) -> ChangeRequest:
    async with AsyncSessionLocal() as s:
        cr = await _load_cr(s, user, cr_id)
        if cr.status not in ("previewed", "pending_approval"):
            raise Conflict(f"Change request is {cr.status}")
        if cr.status == "pending_approval":
            cr.approval_status = "withdrawn"
        cr.status = "rejected"
        await replace.discard(s, cr)
        await audit.record(s, **_cr_audit(cr, ctx), action_type="reject", status="rejected")
        await s.commit()
        return cr


async def execute(user: User, cr_id: str, confirm: bool, confirm_phrase: str | None = None,
                  ctx: dict | None = None) -> ChangeRequest:
    if not confirm:
        raise SafetyError("Confirmation required")
    async with AsyncSessionLocal() as s:
        cr = await _load_cr(s, user, cr_id)
        if cr.status != "previewed":
            raise Conflict(f"Change request is already {cr.status}")
        if cr.expires_at < datetime.now(timezone.utc):
            cr.status = "expired"
            await replace.discard(s, cr)
            await s.commit()
            raise Gone("Preview expired; preview the statement again")
        if cr.confirm_phrase and (confirm_phrase or "").strip() != cr.confirm_phrase:
            raise SafetyError(f"Type the table name '{cr.confirm_phrase}' to confirm this change")
        if cr.kind != replace.KIND:  # a re-upload has no SQL to re-check; it only touches the user's own table
            c = classify(cr.sql)  # re-check: policy may have changed or role been revoked since preview
            if sql_hash(c.sql) != cr.sql_hash or not decide(c, user.role).allowed:
                raise Forbidden("Statement no longer allowed")
        elif user.role == "viewer":
            raise Forbidden("Your account can only read data (viewer)")
        if cr.approval_status == "required":  # confirmed by the requester; now an approver decides (D38)
            cr.status, cr.approval_status = "pending_approval", "pending"
            cr.expires_at = datetime.now(timezone.utc) + approval_ttl()
            await audit.record(s, **_cr_audit(cr, ctx), action_type="request_approval", status="pending",
                               plan_json={"reasons": cr.approval_reasons})
            await s.commit()
            return cr
        await audit.record(s, **_cr_audit(cr, ctx), action_type="execute", status="confirmed")
        await s.commit()  # release the row lock before the long transaction
    if (cr.preview or {}).get("work_session_id"):
        return await _apply_to_copy(user, cr_id, cr.preview["work_session_id"], ctx)
    return await _apply(user, cr_id, ctx)


async def _apply_to_copy(user: User, cr_id: str, ws_id: str, ctx: dict | None) -> ChangeRequest:
    """A statement confirmed in an edit session: run it on the working copies (search_path
    `<schema>_work, <schema>`) as the user's read-write role. No snapshot or version: the copies
    are scratch until the session is committed (D40)."""
    schema = user.schema_name
    start = time.monotonic()
    async with AsyncSessionLocal() as s:
        try:
            ws = (await s.execute(select(WorkSession).where(WorkSession.id == ws_id, WorkSession.user_id == user.id)
                                  .with_for_update())).scalars().first()
            if ws is None or ws.status != "active":
                raise Conflict("The edit session is no longer open; preview the statement again")
            cr = await _load_cr(s, user, cr_id)
            with work_scope(WorkScope(schema, ws_id)):
                login = (await s.execute(text("SELECT session_user"))).scalar()
                await set_user_scope(s, schema, "rw", timeout_s=int(cfg("safety", "write_timeout_seconds", default=60)))
                result = await s.execute(user_sql(cr.sql))
                rows = max(int(result.rowcount or 0), 0)
                await _assert_identity(s, user, cr, expected=(rw_role(schema), login))
                await reset_scope(s)
            from backend.safety import worksession
            await worksession.record_statement(s, ws, cr)
            cr.status, cr.rows_affected, cr.version_ids = "executed", rows, []
            cr.executed_at = datetime.now(timezone.utc)
            ms = int((time.monotonic() - start) * 1000)
            await audit.record(s, **_cr_audit(cr, ctx), action_type="execute", final_sql_executed=cr.sql,
                               rows_affected=rows, status="executed", duration_ms=ms, plan_json={"work_session": ws_id})
            await s.commit()
            return cr
        except SafetyError:
            await s.rollback()
            raise
        except Exception as e:
            await s.rollback()
            msg = _err(e)
            async with AsyncSessionLocal() as s2:
                failed = await _load_cr(s2, user, cr_id)
                failed.status, failed.error = "failed", msg
                await audit.record(s2, **_cr_audit(failed, ctx), action_type="execute", final_sql_executed=failed.sql,
                                   status="rolled_back", error=msg, plan_json={"work_session": ws_id})
                await s2.commit()
            raise SafetyError(f"Execution failed and was rolled back: {msg}") from e


def approval_ttl() -> timedelta:
    return timedelta(hours=float(cfg("approval", "ttl_hours", default=24)))


async def _apply(user: User, cr_id: str, ctx: dict | None) -> ChangeRequest:
    """Run a confirmed (and, if needed, approved) change as `user`, its requester."""
    schema = user.schema_name
    start = time.monotonic()
    async with AsyncSessionLocal() as s:
        try:
            cr = await _load_cr(s, user, cr_id)
            parents: dict[str, TableVersion | None] = {}
            for t in cr.target_tables:
                parent = await versions.latest_version(s, user.id, t)
                if parent is None and (await versions.table_state(s, schema, t, count_rows=False)).exists:
                    # A table the app never versioned (e.g. created before v2): baseline it first.
                    parent = await versions.record_version(s, user_id=user.id, schema=schema, table=t,
                                                           action="baseline", datasource_id=cr.datasource_id, parent=None)
                parents[t] = parent
                if parent is not None and cr.kind not in INVERSE_SQL_KINDS:
                    await versions.snapshot(s, schema, parent)

            if cr.kind == replace.KIND:
                rows = await replace.apply(s, schema, cr)
            else:
                login = (await s.execute(text("SELECT session_user"))).scalar()
                await set_user_scope(s, schema, "rw", timeout_s=int(cfg("safety", "write_timeout_seconds", default=60)))
                result = await s.execute(user_sql(cr.sql))
                rows = max(int(result.rowcount or 0), 0)
                await _assert_identity(s, user, cr, expected=(rw_role(schema), login))
                await reset_scope(s)

            new_ids = []
            for t, parent in parents.items():
                v = await versions.record_version(
                    s, user_id=user.id, schema=schema, table=t, action=_version_action(cr.kind),
                    datasource_id=cr.datasource_id, parent=parent, change_request_id=cr.id,
                    source=(cr.preview or {}).get("source") if cr.kind == replace.KIND else None)
                new_ids.append(v.id)
                await versions.prune(s, user.id, t)

            cr.status, cr.rows_affected, cr.version_ids = "executed", rows, new_ids
            cr.executed_at = datetime.now(timezone.utc)
            ms = int((time.monotonic() - start) * 1000)
            cr.preview = {**(cr.preview or {}), "duration_ms": ms}
            before = next((p.id for p in parents.values() if p is not None), None)
            await audit.record(s, **_cr_audit(cr, ctx), action_type="execute", final_sql_executed=cr.sql,
                               rows_affected=rows, status="executed", duration_ms=ms,
                               before_snapshot_ref=before, after_version_ref=new_ids[0] if new_ids else None,
                               plan_json={"approved_by": cr.approved_by} if cr.approved_by else None)
            await s.commit()  # the change, its snapshot, its version and its audit row: all or nothing
            return cr
        except SafetyError:
            await s.rollback()
            raise
        except Exception as e:
            await s.rollback()
            msg = _err(e)
            async with AsyncSessionLocal() as s2:
                failed = await _load_cr(s2, user, cr_id)
                failed.status, failed.error = "failed", msg
                await replace.discard(s2, failed)
                await audit.record(s2, **_cr_audit(failed, ctx), action_type="execute", final_sql_executed=failed.sql,
                                   status="rolled_back", error=msg,
                                   duration_ms=int((time.monotonic() - start) * 1000))
                await s2.commit()
            raise SafetyError(f"Execution failed and was rolled back: {msg}") from e


async def _assert_identity(s: AsyncSession, user: User, cr: ChangeRequest, expected: tuple[str, str]) -> None:
    """The statement must not have changed who the session is. Anything that does (it would
    have to slip past the function allowlist and the revoked set_config) aborts the change."""
    got = tuple((await s.execute(text("SELECT current_user, session_user"))).one())
    if got != expected:
        log.error("security: confirmed change %s of user %s ended as %s, expected %s; rolled back",
                  cr.id, user.id, got, expected)
        raise IdentityChanged("security check failed: the statement changed the session's role")


# ----------------------------------------------------------------------------- approvals (D38)

async def _load_for_decision(s: AsyncSession, approver: User, cr_id: str) -> tuple[ChangeRequest, User]:
    if not can_approve(approver.role):
        raise Forbidden("Only approvers and admins can decide on changes")
    cr = (await s.execute(select(ChangeRequest).where(ChangeRequest.id == cr_id).with_for_update())).scalars().first()
    if not cr:
        raise NotFound("Change request not found")
    if cr.user_id == approver.id:
        raise Forbidden("You cannot approve or reject your own change")
    if cr.status != "pending_approval":
        raise Conflict(f"Change request is {cr.status}")
    if cr.expires_at < datetime.now(timezone.utc):
        cr.status, cr.approval_status = "expired", "expired"
        await replace.discard(s, cr)
        await s.commit()
        raise Gone("This request expired before it was decided")
    requester = await s.get(User, cr.user_id)
    return cr, requester


async def _current_effect(requester: User, cr: ChangeRequest) -> tuple[int, dict[str, int]]:
    """Rows the statement would affect now, and the target tables' row counts, for the
    staleness check. A dry run like the preview's, rolled back."""
    async with AsyncSessionLocal() as s:
        counts = {t: (await versions.table_state(s, requester.schema_name, t)).row_count for t in cr.target_tables}
        await s.rollback()
    if cr.kind not in DML_KINDS:
        return sum(counts.values()) if cr.kind in ("drop_table", "truncate") else 0, counts
    async with sandbox.dryrun_session(requester.schema_name) as ds:
        result = await ds.execute(user_sql(cr.sql))
        return max(int(result.rowcount or 0), 0), counts


async def approve(approver: User, cr_id: str, note: str | None = None, ctx: dict | None = None) -> ChangeRequest:
    """An approver (not the requester) approves a pending change; it runs as the requester.
    If the data changed since the preview (other rows would be affected), it is not run: the
    request becomes stale and the requester must preview it again."""
    async with AsyncSessionLocal() as s:
        cr, requester = await _load_for_decision(s, approver, cr_id)
        await s.commit()
    if cr.kind != replace.KIND:
        c = classify(cr.sql)
        if sql_hash(c.sql) != cr.sql_hash or not decide(c, requester.role).allowed:
            raise Forbidden("The requester may no longer run this statement")
        try:
            rows, counts = await _current_effect(requester, cr)
        except SafetyError:
            raise
        except Exception as e:
            raise SafetyError(f"Dry run failed: {_err(e)}") from e
        before = cr.preview or {}
        if rows != before.get("affected_rows") or counts != before.get("table_rows"):
            async with AsyncSessionLocal() as s:
                cr = (await s.execute(select(ChangeRequest).where(ChangeRequest.id == cr_id).with_for_update())).scalars().one()
                cr.status, cr.approval_status = "stale", "stale"
                cr.approved_by, cr.approved_at = approver.id, datetime.now(timezone.utc)
                cr.approval_note = f"The data changed: {rows} rows would now be affected, not {before.get('affected_rows')}"
                await _decision_audit(s, cr, approver, requester, "stale", ctx)
                await s.commit()
            raise Conflict(f"The data changed since the preview ({rows} rows would now be affected instead of "
                           f"{before.get('affected_rows')}); the requester must preview it again")
    async with AsyncSessionLocal() as s:
        cr, requester = await _load_for_decision(s, approver, cr_id)  # still pending (locked again)
        cr.approval_status, cr.approved_by, cr.approved_at = "approved", approver.id, datetime.now(timezone.utc)
        cr.approval_note = (note or "").strip() or None
        await _decision_audit(s, cr, approver, requester, "approved", ctx)
        await s.commit()
    return await _apply(requester, cr_id, ctx)


async def reject_approval(approver: User, cr_id: str, note: str, ctx: dict | None = None) -> ChangeRequest:
    if not (note or "").strip():
        raise SafetyError("Say why the change is rejected")
    async with AsyncSessionLocal() as s:
        cr, requester = await _load_for_decision(s, approver, cr_id)
        cr.status, cr.approval_status = "rejected", "rejected"
        cr.approved_by, cr.approved_at, cr.approval_note = approver.id, datetime.now(timezone.utc), note.strip()
        await replace.discard(s, cr)
        await _decision_audit(s, cr, approver, requester, "rejected", ctx)
        await s.commit()
        return cr


async def _decision_audit(s: AsyncSession, cr: ChangeRequest, approver: User, requester: User, outcome: str,
                          ctx: dict | None) -> None:
    """One entry in each user's log: the approver's decision, and what happened to the request."""
    plan = {"requester": requester.email, "approver": approver.email, "note": cr.approval_note,
            "reasons": cr.approval_reasons}
    base = _cr_audit(cr, ctx)
    action = {"approved": "approve", "rejected": "reject_approval", "stale": "approve"}[outcome]
    await audit.record(s, **(base | {"user_id": approver.id, "datasource_id": None}), action_type=action,
                       status=outcome, plan_json=plan)
    await audit.record(s, **(base | {"session_id": None}), action_type=action, status=outcome, plan_json=plan)


# ----------------------------------------------------------------------------- undo

async def undo(user: User, cr_id: str, ctx: dict | None = None) -> ChangeRequest:
    schema = user.schema_name
    async with AsyncSessionLocal() as s:
        try:
            cr = await _load_cr(s, user, cr_id)
            if cr.status != "executed":
                raise Conflict(f"Only executed changes can be undone (this one is {cr.status})")
            if not (cr.preview or {}).get("undo_available", False):
                raise Gone("This change was too large to snapshot and cannot be undone")

            made = (await s.execute(select(TableVersion).where(TableVersion.id.in_(cr.version_ids or []))
                                    )).scalars().all()
            latest_of: dict[str, TableVersion] = {}
            for v in made:
                latest = await versions.latest_version(s, user.id, v.table_name)
                # The table must still be in the state this change produced: either it is the
                # newest version, or the newest version is an undo that restored exactly it.
                if latest is None or not (latest.id == v.id or (latest.action == "undo" and latest.restored_from_id == v.id)):
                    raise Conflict(f"{v.table_name} changed again after this; undo the newer change first")
                latest_of[v.table_name] = latest

            new_ids = []
            for v in made:
                latest = latest_of[v.table_name]
                parent = await s.get(TableVersion, v.parent_id) if v.parent_id else None
                if cr.kind in INVERSE_SQL_KINDS:
                    inverse = (cr.preview or {}).get("inverse_sql")
                    if inverse:
                        await set_user_scope(s, schema, "rw")
                        await s.execute(user_sql(inverse))
                        await reset_scope(s)
                elif parent is None:
                    # The change created this table; undoing it removes the table.
                    await s.execute(text(f'DROP TABLE IF EXISTS "{schema}"."{v.table_name}"'))
                else:
                    if not parent.snapshot_table and not parent.is_dropped:
                        raise Gone(f"The snapshot for {v.table_name} v{parent.version} was pruned (retention limit)")
                    await versions.snapshot(s, schema, latest)  # keep the undone state too (audit/redo)
                    await versions.restore(s, schema, parent)
                nv = await versions.record_version(s, user_id=user.id, schema=schema, table=v.table_name,
                                                   action="undo", datasource_id=v.datasource_id, parent=latest,
                                                   change_request_id=cr.id, restored_from=parent)
                new_ids.append(nv.id)

                await versions.prune(s, user.id, v.table_name)

            cr.status = "undone"
            cr.preview = {**(cr.preview or {}), "undo_version_ids": new_ids}
            await audit.record(s, **_cr_audit(cr, ctx), action_type="undo", status="executed",
                               final_sql_executed=f"-- undo of change {cr.id}",
                               before_snapshot_ref=next(iter(latest_of.values())).id if latest_of else None,
                               after_version_ref=new_ids[0] if new_ids else None)
            await s.commit()
            return cr
        except Exception as e:
            await s.rollback()
            if isinstance(e, NotFound):
                raise  # not this user's change: don't write their id into someone else's trail
            await audit.record(user_id=user.id, action_type="undo", change_request_id=cr_id,
                               session_id=(ctx or {}).get("session_id"), status="failed", error=str(e)[:500])
            raise
