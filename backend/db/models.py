from sqlalchemy import Column, String, Integer, DateTime, Boolean, ForeignKey, JSON, Text, UniqueConstraint, Index
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .database import Base

class User(Base):
    __tablename__ = "users"
    
    id = Column(String, primary_key=True, index=True) # UUID string
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    schema_name = Column(String, unique=True, nullable=False) # e.g., "u_12345"
    role = Column(String, nullable=False, server_default="editor")  # viewer | editor | approver | admin (D38)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    datasources = relationship("Datasource", back_populates="user", cascade="all, delete-orphan")


class Datasource(Base):
    __tablename__ = "datasources"
    
    id = Column(String, primary_key=True, index=True) # UUID string
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    table_count = Column(Integer, default=0)
    row_count = Column(Integer, default=0)
    source_kind = Column(String, nullable=False, server_default="csv")  # csv | pdf
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="datasources")
    query_runs = relationship("QueryRun", back_populates="datasource", cascade="all, delete-orphan")


class QueryRun(Base):
    __tablename__ = "query_runs"
    
    id = Column(String, primary_key=True, index=True) # UUID string
    datasource_id = Column(String, ForeignKey("datasources.id"), nullable=False)
    question = Column(String, nullable=False)
    status = Column(String, nullable=False) # running, done, error
    final_sql = Column(String, nullable=True)
    results = Column(JSON, nullable=True) # stores columns, rows, explanation, metrics
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    datasource = relationship("Datasource", back_populates="query_runs")

class TableEmbedding(Base):
    __tablename__ = "table_embeddings"

    id = Column(String, primary_key=True, index=True)
    datasource_id = Column(String, ForeignKey("datasources.id"), nullable=False)
    table_name = Column(String, nullable=False)
    description = Column(String, nullable=False)
    embedding = Column(Vector(384)) # all-MiniLM-L6-v2 outputs 384 dims
    
    datasource = relationship("Datasource")


class DocumentChunk(Base):
    """A piece of a PDF page's text (outside its tables), for document answers (D33)."""
    __tablename__ = "document_chunks"
    __table_args__ = (Index("ix_document_chunks_datasource", "datasource_id", "page", "chunk_index"),)

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    datasource_id = Column(String, ForeignKey("datasources.id", ondelete="CASCADE"), nullable=False)
    page = Column(Integer, nullable=False)
    chunk_index = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    ocr = Column(Boolean, nullable=False, server_default="false")
    embedding = Column(Vector(384), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ProtectedColumn(Base):
    """A column of a user's table that an admin protected: changes to it wait for an approver (D38)."""
    __tablename__ = "protected_columns"
    __table_args__ = (UniqueConstraint("owner_user_id", "table_name", "column_name", name="uq_protected_columns"),)

    id = Column(String, primary_key=True)
    owner_user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    table_name = Column(String, nullable=False)
    column_name = Column(String, nullable=False)
    created_by = Column(String, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WorkSession(Base):
    """An edit session: a datasource's tables copied to `<schema>_work`, changed there, then
    committed (replacing the originals) or rolled back (D40)."""
    __tablename__ = "work_sessions"

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    datasource_id = Column(String, ForeignKey("datasources.id", ondelete="CASCADE"), nullable=False)
    status = Column(String, nullable=False, server_default="active")  # active | committing | committed | rolled_back | expired
    tables = Column(JSON, nullable=False)
    base_versions = Column(JSON, nullable=False)
    columns_touched = Column(JSON, nullable=False)
    statements = Column(Integer, nullable=False, server_default="0")
    risky = Column(Boolean, nullable=False, server_default="false")
    commit_change_request_ids = Column(JSON, nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_activity_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)


class TableVersion(Base):
    """One row per state of a user table. The live table always holds the latest version.

    When a change supersedes a version, that version's content is copied to
    `sqlsense_snapshots.<snapshot_table>` first, so it can be restored (undo).
    """
    __tablename__ = "table_versions"
    __table_args__ = (
        UniqueConstraint("user_id", "table_name", "version", name="uq_table_versions_user_table_version"),
        Index("ix_table_versions_lookup", "user_id", "table_name"),
    )

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    datasource_id = Column(String, ForeignKey("datasources.id", ondelete="SET NULL"), nullable=True)
    table_name = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    parent_id = Column(String, ForeignKey("table_versions.id"), nullable=True)
    restored_from_id = Column(String, ForeignKey("table_versions.id"), nullable=True)
    action = Column(String, nullable=False)  # upload | reupload | write | ddl | undo | baseline | delete
    change_request_id = Column(String, nullable=True)
    row_count = Column(Integer, nullable=True)
    columns = Column(JSON, nullable=True)      # [{"name", "type"}]
    index_defs = Column(JSON, nullable=True)   # [CREATE INDEX ...] to rebuild on restore
    is_dropped = Column(Boolean, nullable=False, server_default="false")
    snapshot_table = Column(String, nullable=True)  # set once superseded; NULL for live or pruned
    profile = Column(JSON, nullable=True)  # see backend/insights/profile.py
    source = Column(JSON, nullable=True)   # {"kind": "csv"|"pdf", "file", "table"?, "pages"?}; NULL for SQL changes
    pruned_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ChangeRequest(Base):
    """Workflow state for a statement that needs preview + confirmation (mutable).
    The immutable record of what happened is the audit log."""
    __tablename__ = "change_requests"

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    datasource_id = Column(String, ForeignKey("datasources.id", ondelete="SET NULL"), nullable=True)
    sql = Column(Text, nullable=False)
    sql_hash = Column(String, nullable=False)
    statement_class = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    target_tables = Column(JSON, nullable=False)
    preview = Column(JSON, nullable=True)
    confirm_phrase = Column(String, nullable=True)   # required text for DANGEROUS statements
    # not_required | required (at preview) | pending (confirmed, waiting) | approved | rejected | stale (D38)
    approval_status = Column(String, nullable=False, server_default="not_required")
    approval_reasons = Column(JSON, nullable=True)
    approved_by = Column(String, ForeignKey("users.id"), nullable=True)  # or rejected by
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approval_note = Column(Text, nullable=True)
    status = Column(String, nullable=False)  # previewed | executed | failed | rejected | expired
    rows_affected = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    version_ids = Column(JSON, nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    executed_at = Column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """Append-only record of every query and change. UPDATE/DELETE/TRUNCATE are blocked by a
    trigger, and reads by users go through row-level security (see migration b7d2…)."""
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_user_time", "user_id", "timestamp"),
        Index("ix_audit_log_change_request", "change_request_id"),
    )

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    session_id = Column(String, nullable=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    action_type = Column(String, nullable=False)  # nl_query | sql_read | preview | execute | reject | undo
    datasource_id = Column(String, nullable=True)
    change_request_id = Column(String, nullable=True)
    original_nl_request = Column(Text, nullable=True)
    generated_sql = Column(Text, nullable=True)
    final_sql_executed = Column(Text, nullable=True)
    statement_class = Column(String, nullable=True)
    target_table = Column(String, nullable=True)
    rows_affected = Column(Integer, nullable=True)
    status = Column(String, nullable=False)  # previewed | confirmed | executed | failed | rolled_back | rejected
    error = Column(Text, nullable=True)
    before_snapshot_ref = Column(String, nullable=True)  # table_versions.id whose snapshot holds the before-image
    after_version_ref = Column(String, nullable=True)
    plan_json = Column(JSON, nullable=True)
    affected_columns = Column(JSON, nullable=True)  # [{name, action, rows_changed?, ...}] (writes)
    duration_ms = Column(Integer, nullable=True)
    model_used = Column(String, nullable=True)
    prompt_version = Column(String, nullable=True)


class SavedQuery(Base):
    __tablename__ = "saved_queries"

    id = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    datasource_id = Column(String, ForeignKey("datasources.id", ondelete="CASCADE"), nullable=True)
    name = Column(String, nullable=False)
    nl_question = Column(Text, nullable=True)
    sql = Column(Text, nullable=False)
    is_template = Column(Boolean, nullable=False, server_default="false")
    parameters = Column(JSON, nullable=True)   # for templates: [{"name", "type", "default"}]
    last_status = Column(String, nullable=True)  # ok | broken | changed
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
