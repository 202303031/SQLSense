"""Safe execution: user roles, read-write per-user roles, table versions, change requests

Revision ID: a1c3e5f7b902
Revises: 7579d6fbffd1
Create Date: 2026-12-13
"""
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f7b902"
down_revision: Union[str, Sequence[str], None] = "7579d6fbffd1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("role", sa.String(), server_default="user", nullable=False))
    op.execute("CREATE SCHEMA IF NOT EXISTS sqlsense_snapshots")
    op.execute("REVOKE ALL ON SCHEMA sqlsense_snapshots FROM PUBLIC")

    op.create_table(
        "table_versions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("datasource_id", sa.String(), sa.ForeignKey("datasources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("table_name", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.String(), sa.ForeignKey("table_versions.id"), nullable=True),
        sa.Column("restored_from_id", sa.String(), sa.ForeignKey("table_versions.id"), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("change_request_id", sa.String(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("columns", sa.JSON(), nullable=True),
        sa.Column("index_defs", sa.JSON(), nullable=True),
        sa.Column("is_dropped", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("snapshot_table", sa.String(), nullable=True),
        sa.Column("pruned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("user_id", "table_name", "version", name="uq_table_versions_user_table_version"),
    )
    op.create_index("ix_table_versions_lookup", "table_versions", ["user_id", "table_name"])

    op.create_table(
        "change_requests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("datasource_id", sa.String(), sa.ForeignKey("datasources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("sql_hash", sa.String(), nullable=False),
        sa.Column("statement_class", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("target_tables", sa.JSON(), nullable=False),
        sa.Column("preview", sa.JSON(), nullable=True),
        sa.Column("confirm_phrase", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("rows_affected", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("version_ids", sa.JSON(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_change_requests_user_id", "change_requests", ["user_id"])

    # Existing users: add the read-write role, hand table ownership to it, and record
    # every existing uploaded table as version 1.
    from backend.db.isolation import provision_sql

    conn = op.get_bind()
    for user_id, schema in conn.execute(sa.text("SELECT id, schema_name FROM users")).fetchall():
        for stmt in provision_sql(schema):
            op.execute(stmt)
        rows = conn.execute(sa.text("""
            SELECT DISTINCT te.datasource_id, te.table_name
            FROM table_embeddings te JOIN datasources d ON d.id = te.datasource_id
            JOIN pg_tables pt ON pt.schemaname = :s AND pt.tablename = te.table_name
            WHERE d.user_id = :u"""), {"s": schema, "u": user_id}).fetchall()
        for ds_id, table in rows:
            conn.execute(sa.text("""
                INSERT INTO table_versions (id, user_id, datasource_id, table_name, version, action)
                VALUES (:id, :u, :ds, :t, 1, 'upload')"""),
                {"id": str(uuid.uuid4()), "u": user_id, "ds": ds_id, "t": table})


def downgrade() -> None:
    op.drop_index("ix_change_requests_user_id", table_name="change_requests")
    op.drop_table("change_requests")
    op.drop_index("ix_table_versions_lookup", table_name="table_versions")
    op.drop_table("table_versions")
    op.execute("DROP SCHEMA IF EXISTS sqlsense_snapshots CASCADE")
    op.drop_column("users", "role")
    # Per-user *_rw roles are left in place: they own user tables, and dropping them would
    # need REASSIGN OWNED per user. TODO(user): remove manually if fully rolling back.
