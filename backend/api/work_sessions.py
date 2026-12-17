"""Edit sessions on working copies (D40).

POST /api/work-sessions                 {datasource_id}: copy its tables and start a session
GET  /api/work-sessions/current         ?datasource_id=: the open session, or null
POST /api/work-sessions/{id}/commit     change requests that replace the originals with the copies
POST /api/work-sessions/{id}/rollback   drop the copies; nothing else changes
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.database import get_db
from ..db.models import Datasource, User
from ..ingest.csv_loader import IngestError
from ..safety import executor, worksession
from .deps import get_current_user
from .sql import _http, cr_out, session_ctx

router = APIRouter(prefix="/api/work-sessions", tags=["work-sessions"])


class StartIn(BaseModel):
    datasource_id: str


async def _own(db: AsyncSession, user: User, datasource_id: str) -> None:
    if not (await db.execute(select(Datasource.id).where(Datasource.id == datasource_id,
                                                         Datasource.user_id == user.id))).first():
        raise HTTPException(status_code=404, detail="Datasource not found")


@router.post("", status_code=201)
async def start(req: StartIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
                ctx: dict = Depends(session_ctx)):
    await _own(db, user, req.datasource_id)
    try:
        return jsonable_encoder(worksession.out(await worksession.start(user, req.datasource_id, ctx)))
    except executor.SafetyError as e:
        raise _http(e)


@router.get("/current")
async def current(datasource_id: str = Query(...), user: User = Depends(get_current_user),
                  db: AsyncSession = Depends(get_db)):
    await _own(db, user, datasource_id)
    return jsonable_encoder(worksession.out(await worksession.open_session(user, datasource_id)))


@router.post("/{ws_id}/commit")
async def commit(ws_id: str, user: User = Depends(get_current_user), ctx: dict = Depends(session_ctx)):
    try:
        ws, made = await worksession.commit(user, ws_id, ctx)
    except executor.SafetyError as e:
        raise _http(e)
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e))
    changes = []
    for cr, report in made:
        out = cr_out(cr)
        out["preview"].pop("report", None)
        changes.append({"change_request": out, "report": jsonable_encoder(report),
                        "confirmation": "type_table_name" if cr.confirm_phrase else "confirm"})
    return {"session": jsonable_encoder(worksession.out(ws)), "changes": changes}


@router.post("/{ws_id}/rollback")
async def rollback(ws_id: str, user: User = Depends(get_current_user), ctx: dict = Depends(session_ctx)):
    try:
        return jsonable_encoder(worksession.out(await worksession.rollback(user, ws_id, ctx)))
    except executor.SafetyError as e:
        raise _http(e)
