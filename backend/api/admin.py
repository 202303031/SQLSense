"""Admin: users' access levels and protected columns (D38).

GET    /api/admin/users                     every user with role and datasource count
PATCH  /api/admin/users/{id}                {role}: viewer | editor | approver | admin
GET    /api/admin/users/{id}/tables         that user's tables, columns, and which are protected
POST   /api/admin/protected-columns         {owner_user_id, table, column}
DELETE /api/admin/protected-columns/{id}
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import log as audit
from ..db.database import get_db
from ..db.models import Datasource, ProtectedColumn, User
from ..safety.policy import ROLES
from .deps import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])


class RoleIn(BaseModel):
    role: str


class ProtectIn(BaseModel):
    owner_user_id: str
    table: str
    column: str


async def _user(db: AsyncSession, user_id: str) -> User:
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    return u


async def _columns(db: AsyncSession, schema: str) -> dict[str, list[tuple[str, str]]]:
    rows = await db.execute(text("""SELECT table_name, column_name, data_type FROM information_schema.columns
                                    WHERE table_schema = :s ORDER BY table_name, ordinal_position"""), {"s": schema})
    out: dict[str, list[tuple[str, str]]] = {}
    for t, c, ty in rows:
        out.setdefault(t, []).append((c, ty))
    return out


@router.get("/users")
async def list_users(admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    counts = dict((await db.execute(select(Datasource.user_id, func.count()).group_by(Datasource.user_id))).all())
    users = (await db.execute(select(User).order_by(User.created_at))).scalars().all()
    return [{"id": u.id, "email": u.email, "role": u.role, "created_at": u.created_at,
             "datasource_count": counts.get(u.id, 0)} for u in users]


@router.patch("/users/{user_id}")
async def set_role(user_id: str, req: RoleIn, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    if req.role not in ROLES:
        raise HTTPException(status_code=422, detail=f"role must be one of {', '.join(ROLES)}")
    u = await _user(db, user_id)
    if u.id == admin.id and req.role != "admin":
        raise HTTPException(status_code=400, detail="You cannot remove your own admin role")
    old, u.role = u.role, req.role
    await audit.record(db, user_id=admin.id, action_type="set_role", status="executed",
                       original_nl_request=f"{u.email}: {old} -> {req.role}", plan_json={"user": u.email, "from": old, "to": req.role})
    await db.commit()
    return {"id": u.id, "email": u.email, "role": u.role}


@router.get("/users/{user_id}/tables")
async def user_tables(user_id: str, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    u = await _user(db, user_id)
    protected = {(p.table_name, p.column_name): p.id for p in (await db.execute(
        select(ProtectedColumn).where(ProtectedColumn.owner_user_id == u.id))).scalars()}
    return [{"table": t, "columns": [{"name": c, "type": ty, "protected_id": protected.get((t, c))} for c, ty in cols]}
            for t, cols in (await _columns(db, u.schema_name)).items()]


@router.post("/protected-columns", status_code=201)
async def protect(req: ProtectIn, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    u = await _user(db, req.owner_user_id)
    if req.column not in {c for c, _ in (await _columns(db, u.schema_name)).get(req.table, [])}:
        raise HTTPException(status_code=404, detail=f"{req.table}.{req.column} not found")
    p = ProtectedColumn(id=str(uuid.uuid4()), owner_user_id=u.id, table_name=req.table, column_name=req.column,
                        created_by=admin.id)
    db.add(p)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="That column is already protected")
    await audit.record(db, user_id=admin.id, action_type="protect_column", status="executed", target_table=req.table,
                       original_nl_request=f"protect {u.email}: {req.table}.{req.column}")
    await db.commit()
    return {"id": p.id, "owner_user_id": u.id, "table": req.table, "column": req.column}


@router.delete("/protected-columns/{pid}")
async def unprotect(pid: str, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    p = await db.get(ProtectedColumn, pid)
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    await audit.record(db, user_id=admin.id, action_type="unprotect_column", status="executed", target_table=p.table_name,
                       original_nl_request=f"unprotect {p.table_name}.{p.column_name}")
    await db.delete(p)
    await db.commit()
    return {"status": "deleted"}
