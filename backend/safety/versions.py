"""Table versions and snapshots (the before-images behind undo).

All functions run as the app owner (outside SET ROLE), in the caller's transaction, so a
snapshot and the change it protects commit or roll back together.

Retention: for each table, snapshots of the newest `safety.snapshot_keep_versions` superseded
versions (default 20) are kept, and none older than `safety.snapshot_max_age_days` (default 30).
Pruned versions keep their metadata; only the stored rows are dropped, so undo past that point
is no longer possible.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import cfg
from backend.db.isolation import SNAPSHOT_SCHEMA, check_schema, ro_role, rw_role
from backend.db.models import TableEmbedding, TableVersion
from backend.ingest.csv_loader import assert_identifier


@dataclass
class TableState:
    exists: bool
    row_count: int = 0
    columns: list[dict] | None = None
    index_defs: list[str] | None = None


def _q(schema: str, table: str) -> str:
    return f'"{check_schema(schema)}"."{assert_identifier(table)}"'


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


async def record_version(session: AsyncSession, *, user_id: str, schema: str, table: str, action: str,
                         datasource_id: str | None, parent: TableVersion | None,
                         change_request_id: str | None = None,
                         restored_from: TableVersion | None = None) -> TableVersion:
    state = await table_state(session, schema, table)
    v = TableVersion(
        id=str(uuid.uuid4()), user_id=user_id, datasource_id=datasource_id or (parent.datasource_id if parent else None),
        table_name=table, version=(parent.version + 1) if parent else 1,
        parent_id=parent.id if parent else None, restored_from_id=restored_from.id if restored_from else None,
        action=action, change_request_id=change_request_id, row_count=state.row_count if state.exists else 0,
        columns=state.columns, index_defs=state.index_defs, is_dropped=not state.exists,
    )
    session.add(v)
    await session.flush()
    await sync_registry(session, v.datasource_id, table, exists=state.exists, columns=state.columns or [])
    return v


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
    version.snapshot_table = name
    version.index_defs = state.index_defs
    version.columns = state.columns
    await session.flush()
    return True


async def restore(session: AsyncSession, schema: str, source: TableVersion) -> None:
    """Make the live table equal to `source` (a superseded version with a snapshot)."""
    table = _q(schema, source.table_name)
    if source.is_dropped:
        await session.execute(text(f"DROP TABLE IF EXISTS {table}"))
        return
    if not source.snapshot_table:
        raise LookupError(f"Version {source.version} of {source.table_name} has no stored snapshot (pruned or too large)")
    snap = f'{SNAPSHOT_SCHEMA}."{source.snapshot_table}"'
    live = await table_state(session, schema, source.table_name, count_rows=False)
    if live.exists and live.columns == source.columns and sorted(live.index_defs or []) == sorted(source.index_defs or []):
        # Same structure: swap the rows only (keeps grants, ownership and indexes).
        await session.execute(text(f"TRUNCATE {table}"))
        await session.execute(text(f"INSERT INTO {table} SELECT * FROM {snap}"))
        return
    # Structure changed (ALTER/DROP/index change): rebuild the table and its indexes.
    await session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    await session.execute(text(f"CREATE TABLE {table} AS TABLE {snap}"))
    await session.execute(text(f"ALTER TABLE {table} OWNER TO {rw_role(schema)}"))
    await session.execute(text(f"GRANT SELECT ON {table} TO {ro_role(schema)}"))
    for ddl in source.index_defs or []:
        await session.execute(text(ddl))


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
