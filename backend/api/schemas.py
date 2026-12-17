from pydantic import BaseModel, ConfigDict, Field, computed_field
from typing import List, Optional, Dict, Any
from datetime import datetime

class User(BaseModel):
    id: str
    email: str
    role: str = "user"

class AuthResponse(BaseModel):
    access_token: str
    user: User

class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)  # bcrypt uses the first 72 bytes

class LoginRequest(BaseModel):
    email: str
    password: str

class Datasource(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    table_count: int
    row_count: int
    source_kind: str = "csv"  # csv | pdf


class UploadResult(Datasource):
    """POST /api/datasources/upload. `report` only for PDFs: what was read and what was skipped."""
    report: Optional[dict[str, Any]] = None

class ColumnInfo(BaseModel):
    name: str
    type: str
    protected: bool = False  # changes to it wait for an approver (D38)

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
    title: str
    prompt: str
    schema_: SchemaResponse = Field(alias="schema", serialization_alias="schema")
    datasource_id: Optional[str] = None

    model_config = ConfigDict(populate_by_name=True)


class AttemptRequest(BaseModel):
    sql: str

class QueryRequest(BaseModel):
    datasource_id: str
    question: str

class QueryRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    datasource_id: str
    question: str
    status: str
    final_sql: Optional[str] = None
    results: Optional[Dict[str, Any]] = None
    created_at: datetime

    @computed_field
    @property
    def sql(self) -> str:
        """Alias of final_sql; the frontend reads `sql`."""
        return self.final_sql or ""
