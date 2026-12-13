"""Before/after diff of a change, computed from table versions and their snapshots."""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.isolation import SNAPSHOT_SCHEMA
from backend.db.models import TableVersion
from backend.safety.versions import latest_version

MAX_DIFF_ROWS = 50


async def _source(s: AsyncSession, schema: str, v: TableVersion) -> str | None:
    """Where the content of version `v` lives now: its snapshot, or the live table if newest."""
    if v.snapshot_table:
        return f'{SNAPSHOT_SCHEMA}."{v.snapshot_table}"'
    latest = await latest_version(s, v.user_id, v.table_name)
    if latest and latest.id == v.id and not v.is_dropped:
        return f'"{schema}"."{v.table_name}"'
    return None


async def version_diff(s: AsyncSession, schema: str, before: TableVersion | None, after: TableVersion | None) -> dict[str, Any]:
    out: dict[str, Any] = {"available": False, "schema_changes": [], "removed": None, "added": None}
    if before is None or after is None:
        out["reason"] = "No before/after versions recorded for this entry"
        return out
    bcols = {c["name"]: c["type"] for c in before.columns or []}
    acols = {c["name"]: c["type"] for c in after.columns or []}
    out["schema_changes"] = (
        [{"column": c, "change": "added", "type": acols[c]} for c in acols if c not in bcols]
        + [{"column": c, "change": "removed", "type": bcols[c]} for c in bcols if c not in acols]
        + [{"column": c, "change": "retyped", "from": bcols[c], "to": acols[c]} for c in bcols if c in acols and bcols[c] != acols[c]]
    )
    out["row_count"] = {"before": before.row_count, "after": after.row_count}
    src_b, src_a = await _source(s, schema, before), await _source(s, schema, after)
    if not src_b:
        out["reason"] = "The before-image is no longer stored (retention limit)"
        return out
    if after.is_dropped:
        out.update(available=True, reason="Table was dropped")
        return out
    if not src_a:
        out["reason"] = "The after-state was superseded and is not stored"
        return out
    if list(bcols) != list(acols):
        out.update(available=True, reason="Structure changed; row diff not shown")
        return out

    async def rows(sql: str) -> dict[str, Any]:
        r = await s.execute(text(sql))
        return {"columns": list(r.keys()), "rows": [list(x) for x in r.fetchall()]}

    out["removed"] = await rows(f"(SELECT * FROM {src_b} EXCEPT ALL SELECT * FROM {src_a}) LIMIT {MAX_DIFF_ROWS}")
    out["added"] = await rows(f"(SELECT * FROM {src_a} EXCEPT ALL SELECT * FROM {src_b}) LIMIT {MAX_DIFF_ROWS}")
    out["available"] = True
    return out
