"""Access levels and approvals (Phase 9, D38)

- users.role: viewer | editor | approver | admin. Existing 'user' rows become 'editor' (they
  keep exactly what they could do); new accounts are editors.
- protected_columns: columns an admin marked protected in a user's table. A change that
  touches one waits for an approver.
- change_requests: approval_status (not_required | required | pending | approved | rejected |
  stale), approval_reasons, approved_by, approved_at, approval_note.

The downgrade maps every role except admin back to 'user' (the levels are lost) and drops the
new table and columns. No database role is touched.

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from backend.core.config import APP_ROLE

revision: str = "a2b3c4d5e6f7"
down_revision: Union[str, Sequence[str], None] = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE users SET role = 'editor' WHERE role = 'user'")
    op.alter_column("users", "role", server_default="editor")
    op.create_check_constraint("ck_users_role", "users", "role IN ('viewer', 'editor', 'approver', 'admin')")

    op.create_table(
        "protected_columns",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("owner_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("table_name", sa.String(), nullable=False),
        sa.Column("column_name", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("owner_user_id", "table_name", "column_name", name="uq_protected_columns"),
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON protected_columns TO {APP_ROLE}")

    op.add_column("change_requests", sa.Column("approval_status", sa.String(), server_default="not_required", nullable=False))
    op.add_column("change_requests", sa.Column("approval_reasons", sa.JSON(), nullable=True))
    op.add_column("change_requests", sa.Column("approved_by", sa.String(), sa.ForeignKey("users.id"), nullable=True))
    op.add_column("change_requests", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("change_requests", sa.Column("approval_note", sa.Text(), nullable=True))
    op.create_index("ix_change_requests_pending", "change_requests", ["approval_status"])


def downgrade() -> None:
    op.drop_index("ix_change_requests_pending", table_name="change_requests")
    for col in ("approval_note", "approved_at", "approved_by", "approval_reasons", "approval_status"):
        op.drop_column("change_requests", col)
    op.drop_table("protected_columns")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.execute("UPDATE users SET role = 'user' WHERE role <> 'admin'")
    op.alter_column("users", "role", server_default="user")
