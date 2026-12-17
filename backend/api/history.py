"""Per-user change history (RLS-enforced) and the admin view of everyone's history."""
import csv
import io
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import export, log as audit
from ..audit.diff import version_diff
from ..db.database import AsyncSessionLocal, get_db
from ..db.models import AuditLog, ChangeRequest, TableVersion, User
from .deps import get_current_user, require_admin

router = APIRouter(tags=["history"])


def _row(a: AuditLog, undo_ok: bool = False) -> dict[str, Any]:
    return jsonable_encoder({c.name: getattr(a, c.name) for c in AuditLog.__table__.columns} | {"undo_available": undo_ok})


class Filters:
    def __init__(self, table: Optional[str] = None, action_type: Optional[str] = None,
                 statement_class: Optional[str] = None, status: Optional[str] = None,
                 date_from: Optional[datetime] = None, date_to: Optional[datetime] = None,
                 datasource_id: Optional[str] = None,
                 limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
        self.where = dict(table=table, action_type=action_type, statement_class=statement_class, status=status,
                          date_from=date_from, date_to=date_to, datasource_id=datasource_id)
        self.limit, self.offset = limit, offset


@router.get("/api/history")
async def my_history(f: Filters = Depends(), user: User = Depends(get_current_user)):
    async with audit.user_history_session(user.id) as s:  # RLS: only this user's rows are visible
        stmt = audit.filtered(audit.base_query(), **f.where)
        total = (await s.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar()
        rows = (await s.execute(stmt.limit(f.limit).offset(f.offset))).scalars().all()
        cr_ids = {r.change_request_id for r in rows if r.change_request_id and r.action_type == "execute" and r.status == "executed"}
        undoable = set()
        if cr_ids:
            crs = (await s.execute(select(ChangeRequest).where(ChangeRequest.id.in_(cr_ids)))).scalars().all()
            undoable = {c.id for c in crs if c.status == "executed" and (c.preview or {}).get("undo_available")}
        items = [_row(r, r.change_request_id in undoable and r.status == "executed" and r.action_type == "execute")
                 for r in rows]
    return {"total": total, "items": items}


def _log_file(body: str, name: str, fmt: str) -> StreamingResponse:
    media = "text/csv" if fmt == "csv" else "text/plain; charset=utf-8"
    return StreamingResponse(iter([body]), media_type=media,
                             headers={"Content-Disposition": f"attachment; filename={name}.{fmt}"})


def _log_name(email: str) -> str:
    return "sqlsense_log_" + "".join(ch if ch.isalnum() else "_" for ch in email.split("@")[0])


async def _approver_emails(rows: list[AuditLog]) -> dict[str, str]:
    ids = {r.plan_json.get("approved_by") for r in rows if isinstance(r.plan_json, dict) and r.plan_json.get("approved_by")}
    if not ids:
        return {}
    async with AsyncSessionLocal() as db:  # users are outside the history reader's view
        return dict((await db.execute(select(User.id, User.email).where(User.id.in_(ids)))).all())


@router.get("/api/history/export.{fmt}")
async def my_log(fmt: str, f: Filters = Depends(), kind: str = Query("changes", pattern="^(changes|all)$"),
                 user: User = Depends(get_current_user)):
    """The caller's own log file (oldest first): `csv` or `log` (plain text). Same filters as
    /api/history without paging; `kind=all` adds reads and questions to the changes."""
    if fmt not in ("csv", "log"):
        raise HTTPException(status_code=404, detail="Use export.csv or export.log")
    async with audit.user_history_session(user.id) as s:
        stmt = audit.filtered(audit.base_query().order_by(None).order_by(AuditLog.timestamp), **f.where)
        if kind == "changes":
            stmt = stmt.where(AuditLog.action_type.in_(export.CHANGE_ACTIONS))
        rows = list((await s.execute(stmt.limit(export.MAX_ENTRIES))).scalars())
        emails = await _approver_emails(rows)  # the rows expire when this RLS session ends: render here
        pairs = [(r, user.email) for r in rows]
        body = export.to_csv(pairs, emails) if fmt == "csv" else export.to_text(pairs, emails, f"SQLSense change log for {user.email}")
    return _log_file(body, _log_name(user.email), fmt)


@router.get("/api/history/{entry_id}/diff")
async def my_diff(entry_id: str, user: User = Depends(get_current_user)):
    async with audit.user_history_session(user.id) as s:
        entry = (await s.execute(select(AuditLog).where(AuditLog.id == entry_id))).scalars().first()
        if not entry:  # someone else's entry is invisible under RLS, so it is a plain 404
            raise HTTPException(status_code=404, detail="History entry not found")
        before_id, after_id = entry.before_snapshot_ref, entry.after_version_ref
    async with AsyncSessionLocal() as s:  # snapshots live outside RLS; ids came from the user's own row
        before = await s.get(TableVersion, before_id) if before_id else None
        after = await s.get(TableVersion, after_id) if after_id else None
        return jsonable_encoder(await version_diff(s, user.schema_name, before, after))


# ------------------------------------------------------------------------------ admin

@router.get("/api/admin/users/{user_id}/log.{fmt}")
async def user_log(user_id: str, fmt: str, f: Filters = Depends(), kind: str = Query("changes", pattern="^(changes|all)$"),
                   admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Any user's log file, as /api/history/export.{csv,log} gives it to that user."""
    if fmt not in ("csv", "log"):
        raise HTTPException(status_code=404, detail="Use log.csv or log.log")
    target = await db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    stmt = audit.filtered(select(AuditLog).where(AuditLog.user_id == user_id).order_by(AuditLog.timestamp), **f.where)
    if kind == "changes":
        stmt = stmt.where(AuditLog.action_type.in_(export.CHANGE_ACTIONS))
    rows = list((await db.execute(stmt.limit(export.MAX_ENTRIES))).scalars())
    emails = await _approver_emails(rows)
    pairs = [(r, target.email) for r in rows]
    body = export.to_csv(pairs, emails) if fmt == "csv" else export.to_text(pairs, emails, f"SQLSense change log for {target.email}")
    return _log_file(body, _log_name(target.email), fmt)


@router.get("/api/admin/history")
async def all_history(f: Filters = Depends(), user_id: Optional[str] = None, email: Optional[str] = None,
                      admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    stmt = audit.filtered(select(AuditLog, User.email).join(User, User.id == AuditLog.user_id)
                          .order_by(AuditLog.timestamp.desc()), **f.where)
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if email:
        stmt = stmt.where(User.email.ilike(f"%{email}%"))
    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar()
    rows = (await db.execute(stmt.limit(f.limit).offset(f.offset))).all()
    return {"total": total, "items": [_row(a) | {"email": e} for a, e in rows]}


_cell = export._formula_safe


@router.get("/api/admin/history/export.csv")
async def export_history(f: Filters = Depends(), user_id: Optional[str] = None, email: Optional[str] = None,
                         admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """The same rows as /api/admin/history with the same filters, without paging (at most 100,000)."""
    stmt = audit.filtered(select(AuditLog, User.email).join(User, User.id == AuditLog.user_id)
                          .order_by(AuditLog.timestamp.desc()), **f.where)
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if email:
        stmt = stmt.where(User.email.ilike(f"%{email}%"))
    cols = [c.name for c in AuditLog.__table__.columns if c.name != "plan_json"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols + ["email"])
    for a, e in (await db.execute(stmt.limit(100_000))).all():
        w.writerow([_cell(getattr(a, c)) for c in cols] + [_cell(e)])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=sqlsense_audit.csv"})
