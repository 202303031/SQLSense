from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime

class User(BaseModel):
    id: str
    email: str

class AuthResponse(BaseModel):
    access_token: str
    user: User

class RegisterRequest(BaseModel):
    email: str
    password: str

class LoginRequest(BaseModel):
    email: str
    password: str

class Datasource(BaseModel):
    id: str
    name: str
    table_count: int
    row_count: int

class ColumnInfo(BaseModel):
    name: str
    type: str

class TableInfo(BaseModel):
    name: str
    columns: List[ColumnInfo]

class SchemaResponse(BaseModel):
    tables: List[TableInfo]

class PreviewResponse(BaseModel):
    columns: List[str]
    rows: List[List[Any]]

class Problem(BaseModel):
    id: str
    datasource_id: str
    title: str
    description: str

class QueryRequest(BaseModel):
    datasource_id: str
    question: str

class QueryRun(BaseModel):
    id: str
    datasource_id: str
    question: str
    status: str
    final_sql: Optional[str] = None
    results: Optional[Dict[str, Any]] = None
    created_at: datetime
