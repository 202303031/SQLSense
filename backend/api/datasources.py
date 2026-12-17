import io
import uuid
from typing import List

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import cfg
from ..db.database import engine, get_db
from ..db.isolation import SNAPSHOT_SCHEMA, adopt_table, work_schema
from ..db.models import Datasource, DocumentChunk, ProtectedColumn, TableEmbedding, TableVersion, User
from ..audit import log as audit
from ..safety import executor, replace, sandbox, versions, worksession
from ..ingest.csv_loader import IngestError, assert_identifier, ingest_csv, unique_table_name
from ..ingest import pdf_extract, pdf_loader
from ..ingest.describe import describe_table
from .deps import get_current_user
from .sql import cr_out, session_ctx
from .schemas import ColumnInfo, Datasource as DatasourceSchema, PreviewResponse, SchemaResponse, TableInfo, UploadResult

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


def _writer(user: User) -> None:
    if user.role == "viewer":
        raise HTTPException(status_code=403, detail="Your account can only read data (viewer)")


def _file_kind(file: UploadFile) -> str:
    """'csv' or 'pdf' by extension, with the size limit of that kind (413 above it)."""
    fname = (file.filename or "").lower()
    kind = "pdf" if fname.endswith(".pdf") else "csv" if fname.endswith(".csv") else None
    if kind is None:
        raise HTTPException(status_code=415, detail="Only .csv and .pdf uploads are supported")
    mb = int(cfg("ingest", "pdf", "max_file_size_mb", default=20) if kind == "pdf"
             else cfg("ingest", "max_file_size_mb", default=50))
    if file.size is not None and file.size > mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File larger than {mb} MB")
    return kind


async def _read_pdf(file: UploadFile) -> pdf_extract.Extraction:
    """Read the upload (at most the size limit) and extract it in a child process."""
    max_bytes = int(cfg("ingest", "pdf", "max_file_size_mb", default=20)) * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File larger than {max_bytes // (1024 * 1024)} MB")
    try:
        return await pdf_extract.run_extract(data)
    except pdf_extract.ExtractError as e:
        raise HTTPException(status_code=413 if e.code in ("too_many_pages", "resources") else 400, detail=str(e))


def _pdf_source(filename: str, t: pdf_extract.PdfTable) -> dict:
    return {"kind": "pdf", "file": filename, "table": t.key, "pages": t.pages}


@router.post("/upload", response_model=UploadResult)
async def upload_datasource(
    file: UploadFile = File(...),
    name: str = Form(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _writer(current_user)
    if _file_kind(file) == "pdf":
        return await _upload_pdf(file, name, current_user, db)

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
    await _register_table(db, current_user, ds, result, file.filename or "upload.csv",
                          {"kind": "csv", "file": file.filename})
    await db.commit()
    await db.refresh(ds)
    return ds


async def _register_table(db: AsyncSession, user: User, ds: Datasource, result, filename: str, source: dict,
                          context: str | None = None) -> None:
    """Describe, hand over, version and log a table that was just loaded for `ds`."""
    await describe_table(user.schema_name, result.table_name, ds.id, db, context=context)
    await adopt_table(db, user.schema_name, result.table_name)
    # The name may have belonged to a deleted datasource, whose versions are kept: continue that chain.
    parent = await versions.latest_version(db, user.id, result.table_name)
    v = await versions.record_version(db, user_id=user.id, schema=user.schema_name, table=result.table_name,
                                      action="upload", datasource_id=ds.id, parent=parent, source=source)
    where = f" ({source['table']})" if source.get("table") else ""
    await audit.record(db, user_id=user.id, action_type="upload", datasource_id=ds.id,
                       original_nl_request=f"upload {filename}{where}", statement_class="DDL",
                       target_table=result.table_name, rows_affected=result.row_count, status="executed",
                       after_version_ref=v.id)


async def _drop_tables(schema_name: str, tables: list[str]) -> None:
    async with engine.begin() as conn:
        for t in tables:
            await conn.execute(text(f'DROP TABLE IF EXISTS "{assert_identifier(schema_name)}"."{assert_identifier(t)}"'))


async def _upload_pdf(file: UploadFile, name: str, user: User, db: AsyncSession) -> dict:
    """One datasource per PDF: a table per detected table, and the text in chunks (D33, D34)."""
    filename = file.filename or "upload.pdf"
    ex = await _read_pdf(file)
    chunks, dropped = pdf_loader.chunks_of(ex)
    if not ex.tables and not chunks:
        reasons = "; ".join(sorted({s["reason"] for s in ex.skipped}))
        raise HTTPException(status_code=400, detail="No tables or text found in the PDF" + (f" ({reasons})" if reasons else ""))

    schema_name = user.schema_name
    loaded: list[tuple[pdf_extract.PdfTable, object]] = []
    try:
        for t in ex.tables:
            table = await unique_table_name(engine, schema_name, f"{name or filename}_{t.key}")
            loaded.append((t, await ingest_csv(io.BytesIO(pdf_loader.table_csv(t)), table, schema_name, engine,
                                               read_options=pdf_loader.PDF_CSV_OPTIONS)))
    except IngestError as e:  # all or nothing: drop the tables already loaded
        await _drop_tables(schema_name, [r.table_name for _, r in loaded])
        bad = ex.tables[len(loaded)]
        raise HTTPException(status_code=400, detail=f"Table {bad.key} (page {bad.page}): {e}")

    ds = Datasource(id=str(uuid.uuid4()), user_id=user.id, name=name, source_kind="pdf",
                    table_count=len(loaded), row_count=sum(r.row_count for _, r in loaded))
    db.add(ds)
    await db.commit()
    tables_out = []
    for t, r in loaded:
        pages = f"pages {t.pages[0]}-{t.pages[-1]}" if len(t.pages) > 1 else f"page {t.page}"
        await _register_table(db, user, ds, r, filename, _pdf_source(filename, t),
                              context=f"a table on {pages} of the PDF {filename}")
        tables_out.append({"name": r.table_name, "source_table": t.key, "pages": t.pages,
                           "row_count": r.row_count, "columns": r.columns})

    vectors = pdf_loader.embed_many([c.text for c in chunks]) if chunks else []
    for c, vec in zip(chunks, vectors or [None] * len(chunks)):
        db.add(DocumentChunk(id=str(uuid.uuid4()), user_id=user.id, datasource_id=ds.id, page=c.page,
                             chunk_index=c.index, text=c.text, ocr=c.ocr, embedding=vec))
    if chunks:
        await audit.record(db, user_id=user.id, action_type="upload", datasource_id=ds.id,
                           original_nl_request=f"upload {filename} (text)", status="executed",
                           rows_affected=len(chunks), plan_json={"text_chunks": len(chunks), "pages": sorted({c.page for c in chunks}),
                                    "ocr_pages": sorted({c.page for c in chunks if c.ocr})})
    await db.commit()
    await db.refresh(ds)
    return {**DatasourceSchema.model_validate(ds).model_dump(),
            "report": pdf_loader.report(ex, tables_out, chunks, skipped_chunks=dropped)}


@router.post("/{datasource_id}/reupload")
async def reupload(
    datasource_id: str,
    file: UploadFile = File(...),
    table: Optional[str] = Form(None),
    source_table: Optional[str] = Form(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: dict = Depends(session_ctx),
):
    """Stage a new version of a table's data and report what would change. Nothing changes
    until the returned change request is confirmed via /api/sql/changes/{id}/confirm.
    A PDF gives one of its tables: `source_table` (e.g. p3_1), or by default the one at the
    position the table last came from (D34)."""
    _writer(current_user)
    kind = _file_kind(file)
    ds = await _owned_datasource(db, datasource_id, current_user)
    if await worksession.blocks_reupload(current_user, ds.id):
        raise HTTPException(status_code=409, detail="This datasource has an open edit session: commit or roll it back first")
    tables = await _tables_of(db, ds.id)
    if table is None:
        if len(tables) != 1:
            raise HTTPException(status_code=400, detail=f"This datasource has {len(tables)} tables: name one in 'table'")
        table = tables[0]
    elif table not in tables:
        raise HTTPException(status_code=404, detail="Table not found")
    filename = file.filename or f"upload.{kind}"
    if kind == "pdf":
        ex = await _read_pdf(file)
        t = await _pick_pdf_table(db, current_user, table, ex, source_table)
        fileobj, label = io.BytesIO(pdf_loader.table_csv(t)), f"{filename} table {t.key}"
        options, source = pdf_loader.PDF_CSV_OPTIONS, _pdf_source(filename, t)
    else:
        if source_table:
            raise HTTPException(status_code=400, detail="'source_table' is only for PDF files")
        fileobj, label, options, source = file.file, filename, None, {"kind": "csv", "file": filename}
    try:
        cr, report = await replace.preview_replace(current_user, ds.id, table, fileobj, label, ctx,
                                                   read_options=options, source=source)
    except IngestError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except executor.SafetyError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    out = cr_out(cr)
    out["preview"].pop("report", None)  # returned once, below
    return {"change_request": out, "report": jsonable_encoder(report),
            "confirmation": "type_table_name" if cr.confirm_phrase else "confirm"}


async def _pick_pdf_table(db: AsyncSession, user: User, table: str, ex: pdf_extract.Extraction,
                          wanted: str | None) -> pdf_extract.PdfTable:
    found = {t.key: t for t in ex.tables}
    listing = ", ".join(found) or "none"
    if not wanted:
        last = await versions.latest_source(db, user.id, table) or {}
        wanted = last.get("table") if last.get("kind") == "pdf" else None
        if wanted is None:  # the table came from a CSV: only an unambiguous PDF will do
            if len(found) == 1:
                return next(iter(found.values()))
            raise HTTPException(status_code=400, detail=f"Name the PDF table in 'source_table'; tables found: {listing}")
    if wanted not in found:
        raise HTTPException(status_code=400, detail=f"The PDF has no table {wanted}; tables found: {listing}")
    return found[wanted]


@router.delete("/{datasource_id}")
async def delete_datasource(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ds = await _owned_datasource(db, datasource_id, current_user)
    await worksession.end_for_datasource(current_user, ds.id)  # drop working copies first (D40)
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
    await db.execute(DocumentChunk.__table__.delete().where(DocumentChunk.datasource_id == ds.id))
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
    scope = await worksession.scope_for(current_user, ds.id)  # in an edit session: the copies' columns
    rows = await db.execute(
        text("""SELECT table_name, column_name, data_type FROM information_schema.columns
                WHERE table_schema = :s AND table_name = ANY(:t) ORDER BY table_name, ordinal_position"""),
        {"s": work_schema(current_user.schema_name) if scope else current_user.schema_name, "t": tables},
    )
    protected = set((await db.execute(select(ProtectedColumn.table_name, ProtectedColumn.column_name).where(
        ProtectedColumn.owner_user_id == current_user.id))).all())
    out: dict[str, list[ColumnInfo]] = {t: [] for t in tables}
    for t, c, ty in rows:
        out[t].append(ColumnInfo(name=c, type=ty, protected=(t, c) in protected))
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
        with worksession.scoped(await worksession.scope_for(current_user, ds.id)):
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
        "quality_score": (v.profile or {}).get("quality_score"), "source": v.source, "created_at": v.created_at,
    } for v in rows.scalars()]
