"""Change reports for table versions, and saved queries (which those reports re-validate)."""
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.database import get_db
from ..db.models import Datasource, SavedQuery, User
from ..insights import changes
from ..safety.classifier import classify
from .deps import get_current_user

router = APIRouter(tags=["insights"])


@router.get("/api/versions/{version_id}/report")
async def version_report(version_id: str, user: User = Depends(get_current_user)):
    """What changed in this version compared with the one before it, which saved and recent
    queries it breaks or changes, and what to do about it."""
    report = await changes.version_report(user, version_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return jsonable_encoder(report)


# ------------------------------------------------------------------------------ saved queries

class SavedQueryIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    sql: str = Field(min_length=1)
    datasource_id: Optional[str] = None
    nl_question: Optional[str] = None
    is_template: bool = False
    parameters: Optional[list[dict[str, Any]]] = None


class SavedQueryPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    sql: Optional[str] = None
    nl_question: Optional[str] = None
    is_template: Optional[bool] = None
    parameters: Optional[list[dict[str, Any]]] = None


def _out(q: SavedQuery) -> dict[str, Any]:
    return jsonable_encoder({c.name: getattr(q, c.name) for c in SavedQuery.__table__.columns if c.name != "user_id"})


def _read_only(sql: str) -> str:
    c = classify(sql)
    if not c.is_read:
        raise HTTPException(status_code=400, detail=f"Only read queries can be saved ({c.statement_class.value}"
                                                    + (f": {'; '.join(c.reasons)})" if c.reasons else ")"))
    return c.sql


async def _owned(db: AsyncSession, user: User, query_id: str) -> SavedQuery:
    q = (await db.execute(select(SavedQuery).where(SavedQuery.id == query_id, SavedQuery.user_id == user.id))
         ).scalars().first()
    if not q:
        raise HTTPException(status_code=404, detail="Saved query not found")
    return q


@router.get("/api/saved-queries")
async def list_saved(datasource_id: Optional[str] = None, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    stmt = select(SavedQuery).where(SavedQuery.user_id == user.id).order_by(SavedQuery.created_at.desc())
    if datasource_id:
        stmt = stmt.where(SavedQuery.datasource_id == datasource_id)
    return [_out(q) for q in (await db.execute(stmt)).scalars()]


@router.post("/api/saved-queries", status_code=201)
async def create_saved(req: SavedQueryIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if req.datasource_id and not (await db.execute(select(Datasource.id).where(
            Datasource.id == req.datasource_id, Datasource.user_id == user.id))).first():
        raise HTTPException(status_code=404, detail="Datasource not found")
    q = SavedQuery(id=str(uuid.uuid4()), user_id=user.id, datasource_id=req.datasource_id, name=req.name,
                   nl_question=req.nl_question, sql=_read_only(req.sql), is_template=req.is_template,
                   parameters=req.parameters)
    db.add(q)
    await db.commit()
    await db.refresh(q)
    return _out(q)


@router.get("/api/saved-queries/{query_id}")
async def get_saved(query_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return _out(await _owned(db, user, query_id))


@router.patch("/api/saved-queries/{query_id}")
async def update_saved(query_id: str, req: SavedQueryPatch, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    q = await _owned(db, user, query_id)
    data = req.model_dump(exclude_unset=True)
    if "sql" in data:
        data["sql"] = _read_only(data["sql"] or "")
        q.last_status, q.last_error = None, None  # a new query: not checked yet
    for k, v in data.items():
        setattr(q, k, v)
    await db.commit()
    await db.refresh(q)
    return _out(q)


@router.delete("/api/saved-queries/{query_id}")
async def delete_saved(query_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await db.delete(await _owned(db, user, query_id))
    await db.commit()
    return {"status": "deleted"}
