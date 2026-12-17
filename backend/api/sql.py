"""Direct SQL with the safety layer: run reads, preview/confirm/reject writes, undo changes."""
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.database import get_db
from ..db.models import ChangeRequest, Datasource, User
from ..safety import executor, worksession
from ..safety.classifier import classify
from ..safety.policy import decide
from .deps import get_current_user

router = APIRouter(prefix="/api/sql", tags=["sql"])


class SqlRequest(BaseModel):
    sql: str
    datasource_id: Optional[str] = None


class ConfirmRequest(BaseModel):
    confirm: bool = False
    confirm_phrase: Optional[str] = None


def session_ctx(x_session_id: Optional[str] = Header(default=None)) -> dict:
    return {"session_id": x_session_id}


def _http(e: executor.SafetyError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=str(e))


async def _check_datasource(db: AsyncSession, user: User, datasource_id: Optional[str]) -> None:
    if datasource_id and not (await db.execute(select(Datasource.id).where(
            Datasource.id == datasource_id, Datasource.user_id == user.id))).first():
        raise HTTPException(status_code=404, detail="Datasource not found")


def cr_out(cr: ChangeRequest) -> dict[str, Any]:
    return jsonable_encoder({
        "id": cr.id, "status": cr.status, "sql": cr.sql, "statement_class": cr.statement_class, "kind": cr.kind,
        "target_tables": cr.target_tables, "preview": cr.preview, "rows_affected": cr.rows_affected,
        "error": cr.error, "version_ids": cr.version_ids, "requires_phrase": bool(cr.confirm_phrase),
        "expires_at": cr.expires_at, "executed_at": cr.executed_at, "created_at": cr.created_at,
        "approval_status": cr.approval_status, "approval_reasons": cr.approval_reasons or [],
        "approved_by": cr.approved_by, "approved_at": cr.approved_at, "approval_note": cr.approval_note,
    })


@router.post("/classify")
async def classify_sql(req: SqlRequest, user: User = Depends(get_current_user)):
    c = classify(req.sql)
    p = decide(c, user.role)
    return {"statement_class": c.statement_class.value, "kind": c.kind, "sql": c.sql,
            "target_tables": c.target_tables, "reasons": c.reasons,
            "allowed": p.allowed, "needs_preview": p.needs_preview, "confirmation": p.confirmation, "denied_reason": p.reason}


@router.post("/run")
async def run_read(req: SqlRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                   ctx: dict = Depends(session_ctx)):
    """READ statements only. Anything else must go through /preview and /changes/{id}/confirm."""
    await _check_datasource(db, user, req.datasource_id)
    try:
        with worksession.scoped(await worksession.scope_for(user, req.datasource_id)):  # D40
            r = await executor.read(user, req.sql, ctx={**ctx, "datasource_id": req.datasource_id})
    except executor.SafetyError as e:
        raise _http(e)
    return jsonable_encoder(r.__dict__)


@router.post("/preview")
async def preview(req: SqlRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                  ctx: dict = Depends(session_ctx)):
    await _check_datasource(db, user, req.datasource_id)
    try:
        with worksession.scoped(await worksession.scope_for(user, req.datasource_id)):  # D40
            p = await executor.preview(user, req.sql, req.datasource_id, ctx)
    except executor.SafetyError as e:
        raise _http(e)
    return jsonable_encoder({
        "change_request_id": p.change_request_id, "statement_class": p.classification.statement_class.value,
        "kind": p.classification.kind, "sql": p.classification.sql, "target_tables": p.classification.target_tables,
        "confirmation": p.confirmation, "affected_rows": p.affected_rows, "table_rows": p.table_rows,
        "sample_before": p.sample_before, "sample_after": p.sample_after, "columns": p.columns,
        "undo_available": p.undo_available, "warnings": p.warnings,
        "expires_at": p.expires_at, "approval_required": bool(p.approval_reasons),
        "approval_reasons": p.approval_reasons,
    })


@router.post("/changes/{cr_id}/confirm")
async def confirm(cr_id: str, req: ConfirmRequest, user: User = Depends(get_current_user),
                  ctx: dict = Depends(session_ctx)):
    try:
        return cr_out(await executor.execute(user, cr_id, req.confirm, req.confirm_phrase, ctx))
    except executor.SafetyError as e:
        raise _http(e)


@router.post("/changes/{cr_id}/reject")
async def reject(cr_id: str, user: User = Depends(get_current_user), ctx: dict = Depends(session_ctx)):
    try:
        return cr_out(await executor.reject(user, cr_id, ctx))
    except executor.SafetyError as e:
        raise _http(e)


@router.post("/changes/{cr_id}/undo")
async def undo(cr_id: str, user: User = Depends(get_current_user), ctx: dict = Depends(session_ctx)):
    try:
        return cr_out(await executor.undo(user, cr_id, ctx))
    except executor.SafetyError as e:
        raise _http(e)
    except LookupError as e:
        raise HTTPException(status_code=410, detail=str(e))


@router.get("/changes/{cr_id}")
async def get_change(cr_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    cr = (await db.execute(select(ChangeRequest).where(ChangeRequest.id == cr_id, ChangeRequest.user_id == user.id))).scalars().first()
    if not cr:
        raise HTTPException(status_code=404, detail="Change request not found")
    return cr_out(cr)
