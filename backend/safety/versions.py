"""Table versions and snapshots (the before-images behind undo).

All functions run as the runtime role (`sqlsense_app`, outside SET ROLE), in the caller's
transaction, so a snapshot and the change it protects commit or roll back together. Snapshots
are owned by the runtime role and readable only by their owner's `_ro` role (change reports
compare against them on the sandbox); user SQL cannot name them (qualified names are rejected).

Retention: for each table, snapshots of the newest `safety.snapshot_keep_versions` superseded
versions (default 20) are kept, and none older than `safety.snapshot_max_age_days` (default 30).
Pruned versions keep their metadata; only the stored rows are dropped, so undo past that point
is no longer possible.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import cfg
from backend.db.isolation import SNAPSHOT_SCHEMA, check_schema, check_table_schema, ro_role, rw_role
from backend.db.models import TableEmbedding, TableVersion
from backend.ingest.csv_loader import assert_identifier
from backend.insights.profile import profile_table

log = logging.getLogger(__name__)


@dataclass
class TableState:
    exists: bool
    row_count: int = 0
    columns: list[dict] | None = None
    index_defs: list[str] | None = None


def _q(schema: str, table: str) -> str:
    schema = schema if schema == SNAPSHOT_SCHEMA else check_table_schema(schema)
    return f'"{schema}"."{assert_identifier(table)}"'


qualified = _q


async def table_state(session: AsyncSession, schema: str, table: str, count_rows: bool = True) -> TableState:
    cols = (await session.execute(text("""
        SELECT column_name, data_type FROM information_schema.columns
        WHERE table_schema = :s AND table_name = :t ORDER BY ordinal_position"""), {"s": schema, "t": table})).fetchall()
    if not cols:
        return TableState(exists=False)
    idx = (await session.execute(text(
        "SELECT indexdef FROM pg_indexes WHERE schemaname = :s AND tablename = :t ORDER BY indexname"),
        {"s": schema, "t": table})).scalars().all()
    n = (await session.execute(text(f"SELECT count(*) FROM {_q(schema, table)}"))).scalar() if count_rows else 0
    return TableState(True, int(n or 0), [{"name": c, "type": t} for c, t in cols], list(idx))


async def latest_version(session: AsyncSession, user_id: str, table: str) -> TableVersion | None:
    return (await session.execute(
        select(TableVersion).where(TableVersion.user_id == user_id, TableVersion.table_name == table)
        .order_by(TableVersion.version.desc()).limit(1)
    )).scalars().first()


async def latest_source(session: AsyncSession, user_id: str, table: str) -> dict | None:
    """The file the table's data last came from (an upload or re-upload; SQL changes have none)."""
    row = await session.execute(select(TableVersion.source).where(
        TableVersion.user_id == user_id, TableVersion.table_name == table, TableVersion.source.is_not(None))
        .order_by(TableVersion.version.desc()).limit(1))
    return row.scalar()


async def record_version(session: AsyncSession, *, user_id: str, schema: str, table: str, action: str,
                         datasource_id: str | None, parent: TableVersion | None,
                         change_request_id: str | None = None,
                         restored_from: TableVersion | None = None,
                         source: dict | None = None) -> TableVersion:
    """`source`: the file the data came from ({"kind": "csv"|"pdf", "file", "table"?, "pages"?}),
    for uploads and re-uploads; an undo keeps the restored version's."""
    state = await table_state(session, schema, table)
    profile = await safe_profile(session, _q(schema, table), state.columns) if state.exists else None
    v = TableVersion(
        id=str(uuid.uuid4()), user_id=user_id, datasource_id=datasource_id or (parent.datasource_id if parent else None),
        table_name=table, version=(parent.version + 1) if parent else 1,
        parent_id=parent.id if parent else None, restored_from_id=restored_from.id if restored_from else None,
        action=action, change_request_id=change_request_id, row_count=state.row_count if state.exists else 0,
        columns=state.columns, index_defs=state.index_defs, is_dropped=not state.exists, profile=profile,
        source=source if source is not None else (restored_from.source if restored_from else None),
    )
    session.add(v)
    await session.flush()
    await sync_registry(session, v.datasource_id, table, exists=state.exists, columns=state.columns or [])
    return v


async def safe_profile(session: AsyncSession, relation: str, columns: list[dict] | None) -> dict | None:
    """Profile in a savepoint: a profiling failure must never abort the change it describes."""
    try:
        async with session.begin_nested():
            return await profile_table(session, relation, columns or [])
    except Exception as e:  # noqa: BLE001 - the profile is advisory
        log.warning("profiling %s failed: %s", relation, e)
        return None


async def relation_of(session: AsyncSession, schema: str, v: TableVersion) -> tuple[str, str] | None:
    """Where the content of version `v` lives now, as (schema, table): its snapshot, or the
    live table if it is the newest version. None if dropped or no longer stored."""
    if v.snapshot_table:
        return SNAPSHOT_SCHEMA, v.snapshot_table
    latest = await latest_version(session, v.user_id, v.table_name)
    if latest and latest.id == v.id and not v.is_dropped:
        return schema, v.table_name
    return None


async def source_of(session: AsyncSession, schema: str, v: TableVersion) -> str | None:
    rel = await relation_of(session, schema, v)
    return _q(*rel) if rel else None


async def sync_registry(session: AsyncSession, datasource_id: str | None, table: str, exists: bool,
                        columns: list[dict]) -> None:
    """Keep table_embeddings (what the agent can see) in line with the tables that exist."""
    if not datasource_id:
        return
    rows = (await session.execute(select(TableEmbedding).where(
        TableEmbedding.datasource_id == datasource_id, TableEmbedding.table_name == table))).scalars().all()
    if exists and not rows:
        session.add(TableEmbedding(id=str(uuid.uuid4()), datasource_id=datasource_id, table_name=table,
                                   description=f"Table {table} with columns: {', '.join(c['name'] for c in columns)}.",
                                   embedding=None))
    elif not exists:
        for r in rows:
            await session.delete(r)


def snapshot_limit() -> int:
    return int(cfg("safety", "snapshot_max_rows", default=2_000_000))


async def snapshot(session: AsyncSession, schema: str, version: TableVersion) -> bool:
    """Copy the live table (the content of `version`) into the snapshot schema.

    Returns False when the table is missing or too large to snapshot."""
    if version.snapshot_table:
        return True
    state = await table_state(session, schema, version.table_name)
    if not state.exists or state.row_count > snapshot_limit():
        return False
    name = f"s_{uuid.UUID(version.id).hex}"
    await session.execute(text(f'CREATE TABLE {SNAPSHOT_SCHEMA}."{name}" AS TABLE {_q(schema, version.table_name)}'))
    await grant_owner_read(session, schema, name)
    version.snapshot_table = name
    version.index_defs = state.index_defs
    version.columns = state.columns
    await session.flush()
    return True


async def grant_owner_read(session: AsyncSession, schema: str, snapshot_table: str) -> None:
    """Let the owner's read-only role (and so the sandbox, on their behalf) read a snapshot or
    staged upload. No other role gets any privilege on it."""
    await session.execute(text(f"GRANT SELECT ON {_q(SNAPSHOT_SCHEMA, snapshot_table)} TO {ro_role(schema)}"))


async def restore(session: AsyncSession, schema: str, source: TableVersion) -> None:
    """Make the live table equal to `source` (a superseded version with a snapshot)."""
    table = _q(schema, source.table_name)
    if source.is_dropped:
        await session.execute(text(f"DROP TABLE IF EXISTS {table}"))
        return
    if not source.snapshot_table:
        raise LookupError(f"Version {source.version} of {source.table_name} has no stored snapshot (pruned or too large)")
    snap = f'{SNAPSHOT_SCHEMA}."{source.snapshot_table}"'
    await replace_contents(session, schema, source.table_name, snap, source.columns or [], source.index_defs)


async def replace_contents(session: AsyncSession, schema: str, table: str, relation: str,
                           columns: list[dict], index_defs: list[str] | None) -> bool:
    """Make the live table hold exactly the rows of `relation` (a snapshot or staged upload).

    Same columns: swap the rows only (keeps grants, ownership and indexes). Otherwise rebuild
    the table and recreate `index_defs` (None keeps none). Returns True if it was rebuilt."""
    live_q = _q(schema, table)
    live = await table_state(session, schema, table, count_rows=False)
    if live.exists and live.columns == columns and (index_defs is None or sorted(live.index_defs or []) == sorted(index_defs)):
        await session.execute(text(f"TRUNCATE {live_q}"))
        await session.execute(text(f"INSERT INTO {live_q} SELECT * FROM {relation}"))
        return False
    await session.execute(text(f"DROP TABLE IF EXISTS {live_q}"))
    await session.execute(text(f"CREATE TABLE {live_q} AS TABLE {relation}"))
    await session.execute(text(f"ALTER TABLE {live_q} OWNER TO {rw_role(schema)}"))
    await session.execute(text(f"GRANT SELECT ON {live_q} TO {ro_role(schema)}"))
    for ddl in index_defs or []:
        await session.execute(text(ddl))
    return True


async def prune(session: AsyncSession, user_id: str, table: str) -> int:
    keep = int(cfg("safety", "snapshot_keep_versions", default=20))
    max_age = timedelta(days=int(cfg("safety", "snapshot_max_age_days", default=30)))
    rows = (await session.execute(
        select(TableVersion).where(TableVersion.user_id == user_id, TableVersion.table_name == table,
                                   TableVersion.snapshot_table.is_not(None))
        .order_by(TableVersion.version.desc()))).scalars().all()
    now, dropped = datetime.now(timezone.utc), 0
    for i, v in enumerate(rows):
        if i >= keep or (v.created_at and now - v.created_at > max_age):
            await session.execute(text(f'DROP TABLE IF EXISTS {SNAPSHOT_SCHEMA}."{v.snapshot_table}"'))
            v.snapshot_table, v.pruned_at = None, now
            dropped += 1
    return dropped
