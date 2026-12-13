"""PDF ingestion: where a datasource and a table version came from, document text chunks

- datasources.source_kind: 'csv' (default, every existing row) or 'pdf'
- table_versions.source: {"kind": "pdf", "file", "table": "p3_1", "pages": [3, 4]} for tables
  read from a PDF ({"kind": "csv", "file"} for CSV uploads; NULL for older rows and for
  versions made by SQL). Re-uploading a PDF finds "the same table" by its `table` key.
- document_chunks: the text of PDF pages in chunks with their embedding, for the agent's
  document answers (D33). Only the API runtime reads it, like table_embeddings: user SQL runs
  on the sandbox roles, which have no privileges on app tables and cannot name them (D25).

Revision ID: e5f6a7b8c9d0
Revises: d1e2f3a4b5c6
Create Date: 2026-12-14
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

from backend.core.config import APP_ROLE

revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = "d1e2f3a4b5c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("datasources", sa.Column("source_kind", sa.String(), server_default="csv", nullable=False))
    op.add_column("table_versions", sa.Column("source", sa.JSON(), nullable=True))
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("datasource_id", sa.String(), sa.ForeignKey("datasources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),  # order within the page
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("ocr", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("embedding", Vector(384), nullable=True),  # NULL when the model was not available
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_document_chunks_datasource", "document_chunks", ["datasource_id", "page", "chunk_index"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON document_chunks TO {APP_ROLE}")


def downgrade() -> None:
    # Dropping the table drops its grants; no role is touched.
    op.drop_index("ix_document_chunks_datasource", table_name="document_chunks")
    op.drop_table("document_chunks")
    op.drop_column("table_versions", "source")
    op.drop_column("datasources", "source_kind")
