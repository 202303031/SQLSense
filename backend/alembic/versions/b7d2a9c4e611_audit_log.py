"""Append-only audit log with row-level security

Revision ID: b7d2a9c4e611
Revises: a1c3e5f7b902
Create Date: 2026-12-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7d2a9c4e611"
down_revision: Union[str, Sequence[str], None] = "a1c3e5f7b902"
branch_labels = None
depends_on = None

READER = "sqlsense_history_reader"


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("action_type", sa.String(), nullable=False),
        sa.Column("datasource_id", sa.String(), nullable=True),
        sa.Column("change_request_id", sa.String(), nullable=True),
        sa.Column("original_nl_request", sa.Text(), nullable=True),
        sa.Column("generated_sql", sa.Text(), nullable=True),
        sa.Column("final_sql_executed", sa.Text(), nullable=True),
        sa.Column("statement_class", sa.String(), nullable=True),
        sa.Column("target_table", sa.String(), nullable=True),
        sa.Column("rows_affected", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("before_snapshot_ref", sa.String(), nullable=True),
        sa.Column("after_version_ref", sa.String(), nullable=True),
        sa.Column("plan_json", sa.JSON(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("model_used", sa.String(), nullable=True),
        sa.Column("prompt_version", sa.String(), nullable=True),
    )
    op.create_index("ix_audit_log_user_time", "audit_log", ["user_id", "timestamp"])
    op.create_index("ix_audit_log_change_request", "audit_log", ["change_request_id"])

    # Append-only: no UPDATE, DELETE or TRUNCATE, whoever asks (only a superuser disabling the
    # trigger, i.e. a deliberate manual action outside the app, can bypass it).
    op.execute("""
        CREATE OR REPLACE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'audit_log is append-only (% blocked)', TG_OP; END $$""")
    op.execute("CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log "
               "FOR EACH ROW EXECUTE FUNCTION audit_log_immutable()")
    op.execute("CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
               "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_immutable()")

    # Per-user isolation in the database: user-facing history queries run as this role, and
    # the policy only exposes rows of the user id set in `sqlsense.user_id` for the transaction.
    op.execute(f"""DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{READER}')
                   THEN CREATE ROLE {READER} NOLOGIN; END IF; END $$""")
    for table in ("audit_log", "change_requests", "table_versions"):
        op.execute(f"GRANT SELECT ON {table} TO {READER}")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY {table}_own_rows ON {table} FOR SELECT TO {READER}
                       USING (user_id = current_setting('sqlsense.user_id', true))""")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {READER}")


def downgrade() -> None:
    for table in ("audit_log", "change_requests", "table_versions"):
        op.execute(f"DROP POLICY IF EXISTS {table}_own_rows ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {table} FROM {READER}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {READER}")
    op.drop_table("audit_log")  # DROP is not blocked by the row/truncate triggers
    op.execute("DROP FUNCTION IF EXISTS audit_log_immutable()")
    # The role is cluster-wide (other databases may use it) and is kept on purpose: it is left
    # with no grants here, and upgrade() only creates it if it is missing (D28).
