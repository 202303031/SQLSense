import uuid
from typing import List

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import cfg
from ..db.database import engine, get_db
from ..db.isolation import SNAPSHOT_SCHEMA, adopt_table
from ..db.models import Datasource, TableEmbedding, TableVersion, User
from ..audit import log as audit
from ..safety import executor, replace, sandbox, versions
from ..ingest.csv_loader import IngestError, assert_identifier, ingest_csv, unique_table_name
from ..ingest.describe import describe_table
from .deps import get_current_user
from .sql import cr_out, session_ctx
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


def _check_csv(file: UploadFile) -> None:
    max_bytes = int(cfg("ingest", "max_file_size_mb", default=50)) * 1024 * 1024
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail=f"File larger than {max_bytes // (1024 * 1024)} MB")
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=415, detail="Only .csv uploads are supported")


@router.post("/upload", response_model=DatasourceSchema)
async def upload_datasource(
    file: UploadFile = File(...),
    name: str = Form(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _check_csv(file)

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
    await adopt_table(db, schema_name, result.table_name)
    # The name may have belonged to a deleted datasource, whose versions are kept: continue that chain.
    parent = await versions.latest_version(db, current_user.id, result.table_name)
    v = await versions.record_version(db, user_id=current_user.id, schema=schema_name, table=result.table_name,
                                      action="upload", datasource_id=ds.id, parent=parent)
    await audit.record(db, user_id=current_user.id, action_type="upload", datasource_id=ds.id,
                       original_nl_request=f"upload {file.filename}", statement_class="DDL",
                       target_table=result.table_name, rows_affected=result.row_count, status="executed",
                       after_version_ref=v.id)
    await db.commit()
    await db.refresh(ds)
    return ds


@router.post("/{datasource_id}/reupload")
async def reupload(
    datasource_id: str,
    file: UploadFile = File(...),
    table: Optional[str] = Form(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: dict = Depends(session_ctx),
):
    """Stage a new version of a table's data and report what would change. Nothing changes
    until the returned change request is confirmed via /api/sql/changes/{id}/confirm."""
    _check_csv(file)
    ds = await _owned_datasource(db, datasource_id, current_user)
    tables = await _tables_of(db, ds.id)
    if table is None:
        if len(tables) != 1:
            raise HTTPException(status_code=400, detail=f"This datasource has {len(tables)} tables: name one in 'table'")
        table = tables[0]
    elif table not in tables:
        raise HTTPException(status_code=404, detail="Table not found")
    try:
        cr, report = await replace.preview_replace(current_user, ds.id, table, file.file, file.filename or "upload.csv", ctx)
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except executor.SafetyError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    out = cr_out(cr)
    out["preview"].pop("report", None)  # returned once, below
    return {"change_request": out, "report": jsonable_encoder(report),
            "confirmation": "type_table_name" if cr.confirm_phrase else "confirm"}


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
        latest = await versions.latest_version(db, current_user.id, t)
        if latest is not None and not latest.is_dropped:  # the history shows the table ended here
            await versions.record_version(db, user_id=current_user.id, schema=schema_name, table=t,
                                          action="delete", datasource_id=ds.id, parent=latest)
    # Deleting a datasource deletes its data, including undo snapshots. Version rows stay (history).
    snaps = await db.execute(select(TableVersion).where(TableVersion.datasource_id == ds.id,
                                                        TableVersion.snapshot_table.is_not(None)))
    for v in snaps.scalars():
        await db.execute(text(f'DROP TABLE IF EXISTS {SNAPSHOT_SCHEMA}."{v.snapshot_table}"'))
        v.snapshot_table = None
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
    try:
        out = await sandbox.run_read(current_user.schema_name, f'SELECT * FROM "{assert_identifier(table)}" LIMIT {limit}', limit)
    except executor.SafetyError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    return PreviewResponse(columns=out.columns, rows=out.rows)


@router.get("/{datasource_id}/versions")
async def list_versions(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_datasource(db, datasource_id, current_user)
    rows = await db.execute(
        select(TableVersion).where(TableVersion.datasource_id == datasource_id, TableVersion.user_id == current_user.id)
        .order_by(TableVersion.table_name, TableVersion.version.desc()))
    return [{
        "id": v.id, "table": v.table_name, "version": v.version, "parent_id": v.parent_id, "action": v.action,
        "change_request_id": v.change_request_id, "row_count": v.row_count, "columns": v.columns,
        "is_dropped": v.is_dropped, "snapshot_stored": bool(v.snapshot_table), "pruned": v.pruned_at is not None,
        "quality_score": (v.profile or {}).get("quality_score"), "created_at": v.created_at,
    } for v in rows.scalars()]
