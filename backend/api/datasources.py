import uuid
from typing import List

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import cfg
from ..db.database import engine, get_db
from ..db.isolation import get_isolated_session
from ..db.models import Datasource, TableEmbedding, User
from ..ingest.csv_loader import IngestError, assert_identifier, ingest_csv, unique_table_name
from ..ingest.describe import describe_table
from .deps import get_current_user
from .schemas import ColumnInfo, Datasource as DatasourceSchema, PreviewResponse, SchemaResponse, TableInfo

router = APIRouter(prefix="/api/datasources", tags=["datasources"])


async def _owned_datasource(db: AsyncSession, datasource_id: str, user: User) -> Datasource:
    ds = (await db.execute(
        select(Datasource).where(Datasource.id == datasource_id, Datasource.user_id == user.id)
    )).scalars().first()
    if not ds:
        raise HTTPException(status_code=404, detail="Datasource not found")
    return ds


async def _tables_of(db: AsyncSession, datasource_id: str) -> list[str]:
    rows = await db.execute(select(TableEmbedding.table_name).where(TableEmbedding.datasource_id == datasource_id))
    return [r[0] for r in rows]


@router.get("", response_model=List[DatasourceSchema])
async def list_datasources(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Datasource).where(Datasource.user_id == current_user.id).order_by(Datasource.created_at.desc())
    )
    return result.scalars().all()


@router.post("/upload", response_model=DatasourceSchema)
async def upload_datasource(
    file: UploadFile = File(...),
    name: str = Form(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    max_bytes = int(cfg("ingest", "max_file_size_mb", default=50)) * 1024 * 1024
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail=f"File larger than {max_bytes // (1024 * 1024)} MB")
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=415, detail="Only .csv uploads are supported")

    schema_name = current_user.schema_name
    table = await unique_table_name(engine, schema_name, name or file.filename or "upload")
    try:
        result = await ingest_csv(file.file, table, schema_name, engine)
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e))

    ds = Datasource(id=str(uuid.uuid4()), user_id=current_user.id, name=name,
                    table_count=1, row_count=result.row_count)
    db.add(ds)
    await db.commit()
    await describe_table(schema_name, result.table_name, ds.id, db)
    await db.refresh(ds)
    return ds


@router.delete("/{datasource_id}")
async def delete_datasource(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ds = await _owned_datasource(db, datasource_id, current_user)
    schema_name = assert_identifier(current_user.schema_name)
    for t in await _tables_of(db, ds.id):
        await db.execute(text(f'DROP TABLE IF EXISTS "{schema_name}"."{assert_identifier(t)}"'))
    await db.execute(TableEmbedding.__table__.delete().where(TableEmbedding.datasource_id == ds.id))
    await db.delete(ds)
    await db.commit()
    return {"status": "deleted"}


@router.get("/{datasource_id}/schema", response_model=SchemaResponse)
async def get_schema(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ds = await _owned_datasource(db, datasource_id, current_user)
    tables = await _tables_of(db, ds.id)
    rows = await db.execute(
        text("""SELECT table_name, column_name, data_type FROM information_schema.columns
                WHERE table_schema = :s AND table_name = ANY(:t) ORDER BY table_name, ordinal_position"""),
        {"s": current_user.schema_name, "t": tables},
    )
    out: dict[str, list[ColumnInfo]] = {t: [] for t in tables}
    for t, c, ty in rows:
        out[t].append(ColumnInfo(name=c, type=ty))
    return SchemaResponse(tables=[TableInfo(name=t, columns=cols) for t, cols in out.items()])


@router.get("/{datasource_id}/preview", response_model=PreviewResponse)
async def preview(
    datasource_id: str,
    table: str = Query(...),
    limit: int = Query(100, ge=1, le=1000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ds = await _owned_datasource(db, datasource_id, current_user)
    if table not in await _tables_of(db, ds.id):
        raise HTTPException(status_code=404, detail="Table not found")
    session = await get_isolated_session(current_user.schema_name)
    try:
        result = await session.execute(text(f'SELECT * FROM "{assert_identifier(table)}" LIMIT :n'), {"n": limit})
        return PreviewResponse(columns=list(result.keys()), rows=[list(r) for r in result.fetchall()])
    finally:
        await session.close()
