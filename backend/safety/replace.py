"""Re-upload: replace a table's contents with a new CSV, through the same confirm/undo path.

preview_replace()  load the CSV into a staging table in `sqlsense_snapshots`, compare it with
                   the live table (backend/insights/changes.py) and store a ChangeRequest of
                   kind `replace_table`. Nothing user-visible changes yet.
apply()            called by executor.execute inside its transaction, after the live table was
                   snapshotted: swap the rows in (or rebuild the table if its columns changed),
                   then drop the staging table. Versioning, audit and undo are the executor's.
"""
from __future__ import annotations

import re
import uuid
from types import SimpleNamespace
from datetime import datetime, timezone
from typing import Any, BinaryIO

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.audit import log as audit
from backend.db.database import AsyncSessionLocal, engine
from backend.db.isolation import SNAPSHOT_SCHEMA
from backend.db.models import ChangeRequest, Datasource, User
from backend.ingest.csv_loader import ingest_csv
from backend.insights import changes
from backend.safety import versions

KIND = "replace_table"


def staged_relation(cr: ChangeRequest) -> tuple[str, str]:
    name = (cr.preview or {}).get("staged_table") or ""
    if not re.fullmatch(r"stage_[0-9a-f]{32}", name):
        raise ValueError("Change request has no valid staged table")
    return SNAPSHOT_SCHEMA, name


async def discard(s: AsyncSession, cr: ChangeRequest) -> None:
    """Drop the staged upload of a replace that will not run."""
    if cr.kind == KIND:
        await s.execute(text(f"DROP TABLE IF EXISTS {versions.qualified(*staged_relation(cr))}"))


async def cleanup_expired(user: User) -> None:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as s:
        stale = (await s.execute(select(ChangeRequest).where(
            ChangeRequest.user_id == user.id, ChangeRequest.kind == KIND, ChangeRequest.status == "previewed",
            ChangeRequest.expires_at < now))).scalars().all()
        for cr in stale:
            await discard(s, cr)
            cr.status = "expired"
        await s.commit()


async def preview_replace(user: User, datasource_id: str, table: str, fileobj: BinaryIO | None, filename: str,
                          ctx: dict | None = None, *, read_options: dict | None = None,
                          source: dict | None = None, from_relation: str | None = None,
                          work_session: dict | None = None) -> tuple[ChangeRequest, dict[str, Any]]:
    """`fileobj` is CSV (for a PDF: one of its tables as CSV, see backend/ingest/pdf_loader.py).
    `source` is stored with the change request and becomes the new version's source.
    `from_relation` (instead of a file): a qualified table to stage, an edit session's working
    copy (D40); `work_session` then is {id, risky, columns} for the approval decision."""
    from backend.safety.executor import PREVIEW_TTL, Conflict, Forbidden, NotFound, protected_columns, sql_hash
    from backend.safety.policy import approval_reasons

    ctx = ctx or {}
    await cleanup_expired(user)
    schema = user.schema_name
    async with AsyncSessionLocal() as s:
        live = await versions.table_state(s, schema, table)
        if not live.exists:
            raise NotFound(f"Table {table} not found")
        current = await versions.latest_version(s, user.id, table)
        if current is None:
            current = await versions.record_version(s, user_id=user.id, schema=schema, table=table,
                                                    action="baseline", datasource_id=datasource_id, parent=None)
            await s.commit()
        pending = (await s.execute(select(ChangeRequest.id).where(
            ChangeRequest.user_id == user.id, ChangeRequest.kind == KIND, ChangeRequest.status == "previewed",
            ChangeRequest.expires_at >= datetime.now(timezone.utc)))).scalars().all()
        old = await changes.side_of(s, user, current)
        protected = await protected_columns(s, user.id, table)
        await s.rollback()
    if user.role == "viewer":
        raise Forbidden("Your account can only read data (viewer)")

    stage = f"stage_{uuid.uuid4().hex}"
    if from_relation is not None:
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE TABLE {SNAPSHOT_SCHEMA}.{stage} AS SELECT * FROM {from_relation}"))
            n = (await conn.execute(text(f"SELECT count(*) FROM {SNAPSHOT_SCHEMA}.{stage}"))).scalar()
        result = SimpleNamespace(row_count=int(n))
    else:
        result = await ingest_csv(fileobj, stage, SNAPSHOT_SCHEMA, engine, read_options=read_options)  # raises IngestError
    try:
        async with AsyncSessionLocal() as s:
            await versions.grant_owner_read(s, schema, stage)  # the report reads it on the sandbox
            await s.commit()
            staged = await versions.table_state(s, SNAPSHOT_SCHEMA, stage)
            profile = await versions.safe_profile(s, versions.qualified(SNAPSHOT_SCHEMA, stage), staged.columns)
            await s.rollback()
        new = changes.Side((SNAPSHOT_SCHEMA, stage), staged.columns or [], profile)
        report = await changes.build_report(user, table, old, new, datasource_id=datasource_id, persist=False)

        breaking = changes.has_breaking_schema_change(report["schema"]) or any(
            q["status"] == "broken" for q in report["queries"])
        undo_ok = live.row_count <= versions.snapshot_limit()
        warnings = []
        if breaking:
            warnings.append("Columns were removed, renamed or retyped, or saved queries break: type the table name to confirm")
        if not undo_ok:
            warnings.append(f"Table is larger than {versions.snapshot_limit():,} rows: this change cannot be undone")
        if staged.columns != live.columns and live.index_defs:
            warnings.append("Columns changed: indexes that no longer apply will be dropped")
        if pending:
            warnings.append(f"{len(pending)} other re-upload(s) of your tables are waiting for confirmation")
        risky = bool(work_session and work_session.get("risky"))
        statement_class = "DANGEROUS" if breaking or not undo_ok or risky else "WRITE"
        # A re-upload replaces every value, so a table with protected columns always waits (D38);
        # a commit only counts the columns the session's statements changed.
        touched = work_session["columns"] if work_session else [c["name"] for c in live.columns or []]
        reasons = approval_reasons(statement_class, user.role, [{"name": c} for c in touched], protected)
        clean_name = re.sub(r"[^\w.\- ]", "_", filename)[:120]
        sql = (f"-- commit edit session: replace table {table} with its working copy ({result.row_count} rows)"
               if work_session else f"-- replace table {table} with uploaded file {clean_name} ({result.row_count} rows)")
        cr = ChangeRequest(
            id=str(uuid.uuid4()), user_id=user.id, datasource_id=datasource_id, sql=sql, sql_hash=sql_hash(sql),
            statement_class=statement_class, kind=KIND, target_tables=[table],
            approval_status="required" if reasons else "not_required", approval_reasons=reasons or None,
            preview={"affected_rows": result.row_count, "table_rows": {table: live.row_count}, "sample_before": None,
                     "undo_available": undo_ok, "warnings": warnings, "staged_table": stage,
                     "base_version_id": old.version_id,
                     "filename": clean_name, "source": source, "report": report,
                     **({"commit_of_work_session": work_session["id"]} if work_session else {})},
            confirm_phrase=table if breaking or not undo_ok else None,
            status="previewed", expires_at=datetime.now(timezone.utc) + PREVIEW_TTL,
        )
        async with AsyncSessionLocal() as s:
            s.add(cr)
            await audit.record(s, user_id=user.id, action_type="preview", session_id=ctx.get("session_id"),
                               datasource_id=datasource_id, change_request_id=cr.id,
                               original_nl_request=f"commit {table}" if work_session else f"reupload {clean_name}", generated_sql=sql,
                               statement_class=cr.statement_class, target_table=[table],
                               rows_affected=result.row_count, status="previewed")
            await s.commit()
        return cr, report
    except BaseException:
        async with AsyncSessionLocal() as s:
            await s.execute(text(f"DROP TABLE IF EXISTS {versions.qualified(SNAPSHOT_SCHEMA, stage)}"))
            await s.commit()
        raise


async def apply(s: AsyncSession, schema: str, cr: ChangeRequest) -> int:
    """Swap the staged rows into the live table. Runs in the executor's transaction."""
    from backend.safety.executor import Conflict, Gone

    table = cr.target_tables[0]
    latest = await versions.latest_version(s, cr.user_id, table)
    if latest is None or latest.id != (cr.preview or {}).get("base_version_id"):
        raise Conflict(f"{table} changed since this re-upload was previewed; upload the file again")
    rel = staged_relation(cr)
    staged = await versions.table_state(s, *rel)
    if not staged.exists:
        raise Gone("The uploaded file is no longer staged; upload it again")
    live = await versions.table_state(s, schema, table, count_rows=False)
    rebuilt = await versions.replace_contents(s, schema, table, versions.qualified(*rel), staged.columns or [], None)
    if rebuilt:  # keep the old indexes whose columns still exist
        for ddl in live.index_defs or []:
            try:
                async with s.begin_nested():
                    await s.execute(text(ddl))
            except Exception:  # noqa: BLE001 - index on a column that is gone
                pass
    await s.execute(text(f"DROP TABLE {versions.qualified(*rel)}"))
    if cr.datasource_id:
        ds = await s.get(Datasource, cr.datasource_id)
        if ds is not None and ds.table_count == 1:
            ds.row_count = staged.row_count
    return staged.row_count
