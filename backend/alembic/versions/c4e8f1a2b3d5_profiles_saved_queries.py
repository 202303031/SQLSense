"""Table version profiles and saved queries

Revision ID: c4e8f1a2b3d5
Revises: b7d2a9c4e611
Create Date: 2026-12-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e8f1a2b3d5"
down_revision: Union[str, Sequence[str], None] = "b7d2a9c4e611"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("table_versions", sa.Column("profile", sa.JSON(), nullable=True))
    op.create_table(
        "saved_queries",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("datasource_id", sa.String(), sa.ForeignKey("datasources.id", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("nl_question", sa.Text(), nullable=True),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("is_template", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=True),
        sa.Column("last_status", sa.String(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_saved_queries_user_id", "saved_queries", ["user_id"])
    # Change reports compare queries against snapshots as the user's _ro role (see D20).
    op.execute(_snapshot_usage("GRANT", "TO"))


def _snapshot_usage(verb: str, prep: str) -> str:
    # Only the roles of users in this database: per-user roles are cluster-wide.
    return f"""DO $$ DECLARE r record; BEGIN
      FOR r IN SELECT u.schema_name || '_ro' AS role FROM users u
               JOIN pg_roles p ON p.rolname = u.schema_name || '_ro' LOOP
        EXECUTE format('{verb} USAGE ON SCHEMA sqlsense_snapshots {prep} %I', r.role);
      END LOOP; END $$"""


def downgrade() -> None:
    op.execute(_snapshot_usage("REVOKE", "FROM"))
    op.drop_index("ix_saved_queries_user_id", table_name="saved_queries")
    op.drop_table("saved_queries")
    op.drop_column("table_versions", "profile")
