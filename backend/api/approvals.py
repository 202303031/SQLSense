"""Changes that wait for an approver (D38).

GET  /api/approvals?scope=pending   approvers/admins: other users' requests waiting for a decision
GET  /api/approvals?scope=mine      anyone: their own requests that needed approval
GET  /api/approvals/count           approvers/admins: how many are waiting (for the badge)
GET  /api/approvals/{id}            the requester, or an approver/admin
POST /api/approvals/{id}/approve    {note?}: runs the change as the requester
POST /api/approvals/{id}/reject     {note}: nothing changes

Approvers see the stored preview (affected columns, counts, up to 10 sample rows) of the
requester's data; they never get access to the requester's schema.
"""
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.database import get_db
from ..db.models import ChangeRequest, Datasource, User
from ..safety import executor, replace
from ..safety.policy import can_approve
from .deps import get_current_user
from .sql import _http, cr_out, session_ctx

router = APIRouter(prefix="/api/approvals", tags=["approvals"])

TRACKED = ("required", "pending", "approved", "rejected", "stale", "expired", "withdrawn")


class Decision(BaseModel):
    note: Optional[str] = None


async def _expire(db: AsyncSession) -> None:
    """Pending requests past their deadline expire (their staged re-uploads are dropped)."""
    stale = (await db.execute(select(ChangeRequest).where(
        ChangeRequest.status == "pending_approval", ChangeRequest.expires_at < datetime.now(timezone.utc)))).scalars().all()
    for cr in stale:
        cr.status, cr.approval_status = "expired", "expired"
        await replace.discard(db, cr)
    if stale:
        await db.commit()


async def _out(db: AsyncSession, crs: list[ChangeRequest]) -> list[dict]:
    ids = {cr.user_id for cr in crs} | {cr.approved_by for cr in crs if cr.approved_by}
    emails = dict((await db.execute(select(User.id, User.email).where(User.id.in_(ids)))).all()) if ids else {}
    ds_ids = {cr.datasource_id for cr in crs if cr.datasource_id}
    names = dict((await db.execute(select(Datasource.id, Datasource.name).where(Datasource.id.in_(ds_ids)))).all()) if ds_ids else {}
    return [cr_out(cr) | {"requester_email": emails.get(cr.user_id), "approver_email": emails.get(cr.approved_by),
                          "datasource_name": names.get(cr.datasource_id)} for cr in crs]


@router.get("")
async def list_approvals(scope: Literal["pending", "mine"] = Query("pending"),
                         user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _expire(db)
    if scope == "pending":
        if not can_approve(user.role):
            raise HTTPException(status_code=403, detail="Only approvers and admins can see pending changes")
        stmt = select(ChangeRequest).where(ChangeRequest.status == "pending_approval", ChangeRequest.user_id != user.id) \
            .order_by(ChangeRequest.created_at)
    else:
        stmt = select(ChangeRequest).where(ChangeRequest.user_id == user.id, ChangeRequest.approval_status.in_(TRACKED[1:])) \
            .order_by(ChangeRequest.created_at.desc()).limit(200)
    return await _out(db, list((await db.execute(stmt)).scalars()))


@router.get("/count")
async def pending_count(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not can_approve(user.role):
        return {"pending": 0}
    await _expire(db)
    n = (await db.execute(select(func.count()).select_from(ChangeRequest).where(
        ChangeRequest.status == "pending_approval", ChangeRequest.user_id != user.id))).scalar()
    return {"pending": n}


@router.get("/{cr_id}")
async def get_approval(cr_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    cr = await db.get(ChangeRequest, cr_id)
    if not cr or (cr.user_id != user.id and not can_approve(user.role)) or cr.approval_status == "not_required":
        raise HTTPException(status_code=404, detail="Change request not found")
    return (await _out(db, [cr]))[0]


@router.post("/{cr_id}/approve")
async def approve(cr_id: str, req: Decision, user: User = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db), ctx: dict = Depends(session_ctx)):
    try:
        cr = await executor.approve(user, cr_id, req.note, ctx)
    except executor.SafetyError as e:
        raise _http(e)
    return (await _out(db, [cr]))[0]


@router.post("/{cr_id}/reject")
async def reject(cr_id: str, req: Decision, user: User = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db), ctx: dict = Depends(session_ctx)):
    try:
        cr = await executor.reject_approval(user, cr_id, req.note or "", ctx)
    except executor.SafetyError as e:
        raise _http(e)
    return (await _out(db, [cr]))[0]
