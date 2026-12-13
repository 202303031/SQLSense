"""Writing and reading the audit log.

`record` only ever INSERTs. User-facing reads go through `user_history_session`, which runs as
`sqlsense_history_reader` under row-level security: even a query that forgets to filter by
user returns only that user's rows.
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Select, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import AsyncSessionLocal
from backend.db.models import AuditLog

READER_ROLE = "sqlsense_history_reader"
FIELDS = {c.name for c in AuditLog.__table__.columns} - {"id", "timestamp"}


async def record(session: AsyncSession | None = None, **fields: Any) -> str:
    """Insert one audit row. Pass `session` to make it part of that transaction (so a change
    and its log entry commit together); otherwise it commits on its own."""
    unknown = set(fields) - FIELDS
    if unknown:
        raise ValueError(f"Unknown audit fields: {unknown}")
    if fields.get("plan_json") is not None:
        fields["plan_json"] = jsonable_encoder(fields["plan_json"])
    if isinstance(fields.get("target_table"), list):
        fields["target_table"] = ",".join(fields["target_table"]) or None
    row = AuditLog(id=str(uuid.uuid4()), **fields)
    if session is not None:
        session.add(row)
        await session.flush()
        return row.id
    async with AsyncSessionLocal() as s:
        s.add(row)
        await s.commit()
    return row.id


@asynccontextmanager
async def user_history_session(user_id: str) -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as s:
        await s.execute(text(f"SET LOCAL ROLE {READER_ROLE}"))
        await s.execute(text("SELECT set_config('sqlsense.user_id', :u, true)"), {"u": user_id})
        try:
            yield s
        finally:
            await s.rollback()


def filtered(stmt: Select, *, table: str | None = None, action_type: str | None = None,
             statement_class: str | None = None, status: str | None = None,
             date_from: datetime | None = None, date_to: datetime | None = None,
             datasource_id: str | None = None) -> Select:
    if table:
        stmt = stmt.where(AuditLog.target_table.ilike(f"%{table}%"))
    if action_type:
        stmt = stmt.where(AuditLog.action_type == action_type)
    if statement_class:
        stmt = stmt.where(AuditLog.statement_class == statement_class)
    if status:
        stmt = stmt.where(AuditLog.status == status)
    if date_from:
        stmt = stmt.where(AuditLog.timestamp >= date_from)
    if date_to:
        stmt = stmt.where(AuditLog.timestamp <= date_to)
    if datasource_id:
        stmt = stmt.where(AuditLog.datasource_id == datasource_id)
    return stmt


def base_query() -> Select:
    return select(AuditLog).order_by(AuditLog.timestamp.desc())
