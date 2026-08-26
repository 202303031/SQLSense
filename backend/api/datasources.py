from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List
import uuid
import os

from ..db.database import get_db
from ..db.models import Datasource, User
from .schemas import Datasource as DatasourceSchema, SchemaResponse
from .deps import get_current_user

router = APIRouter(prefix="/api/datasources", tags=["datasources"])

@router.get("", response_model=List[DatasourceSchema])
async def list_datasources(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(Datasource).where(Datasource.user_id == current_user.id))
    datasources = result.scalars().all()
    return datasources

@router.delete("/{datasource_id}")
async def delete_datasource(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    result = await db.execute(
        select(Datasource).where(Datasource.id == datasource_id, Datasource.user_id == current_user.id)
    )
    ds = result.scalars().first()
    if not ds:
        raise HTTPException(status_code=404, detail="Datasource not found")
        
    await db.delete(ds)
    # Note: We should also drop the actual table in postgres!
    # We will implement this as part of the schema isolation layer.
    
    await db.commit()
    return {"status": "deleted"}

@router.post("/upload", response_model=DatasourceSchema)
async def upload_datasource(
    file: UploadFile = File(...),
    name: str = Form(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # This will be wired up to csv_loader.py
    # For now, it's a stub
    ds_id = str(uuid.uuid4())
    new_ds = Datasource(
        id=ds_id,
        user_id=current_user.id,
        name=name,
        table_count=1,
        row_count=0 # updated during ingestion
    )
    db.add(new_ds)
    await db.commit()
    await db.refresh(new_ds)
    
    return new_ds

@router.get("/{datasource_id}/schema", response_model=SchemaResponse)
async def get_schema(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # This will query the information_schema to return the actual tables and columns.
    # Stub returning empty for now
    return SchemaResponse(tables=[])
