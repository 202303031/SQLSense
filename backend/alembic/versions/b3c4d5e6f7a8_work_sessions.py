"""Edit sessions on working copies (Phase 11, D40)

work_sessions: one row per edit session on a datasource. Its tables are copied into the user's
`<schema>_work` schema (created by the API on first use, owned by sqlsense_app, tables owned by
the user's _rw role); statements in the session change only the copies until it is committed
(through the re-upload path: change report, approval, version, undo) or rolled back.
At most one active or committing session per datasource.

The downgrade drops the table and every `u_<hex>_work` schema with its copies (uncommitted
work is lost; nothing else is touched, no role is dropped).

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from backend.core.config import APP_ROLE

revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, Sequence[str], None] = "a2b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_sessions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("datasource_id", sa.String(), sa.ForeignKey("datasources.id", ondelete="CASCADE"), nullable=False),
        # active | committing | committed | rolled_back | expired
        sa.Column("status", sa.String(), nullable=False, server_default="active"),
        sa.Column("tables", sa.JSON(), nullable=False),
        sa.Column("base_versions", sa.JSON(), nullable=False),      # {table: table_versions.id at start}
        sa.Column("columns_touched", sa.JSON(), nullable=False),    # {table: {column: action}}
        sa.Column("statements", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("risky", sa.Boolean(), nullable=False, server_default="false"),  # ran DANGEROUS or DDL
        sa.Column("commit_change_request_ids", sa.JSON(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_work_sessions_open", "work_sessions", ["datasource_id"], unique=True,
                    postgresql_where=sa.text("status IN ('active', 'committing')"))
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON work_sessions TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("""DO $$ DECLARE r record; BEGIN
        FOR r IN SELECT nspname FROM pg_namespace WHERE nspname ~ '^u_[0-9a-f]{32}_work$' LOOP
          EXECUTE format('DROP SCHEMA %I CASCADE', r.nspname);
        END LOOP; END $$""")
    op.drop_index("uq_work_sessions_open", table_name="work_sessions")
    op.drop_table("work_sessions")
