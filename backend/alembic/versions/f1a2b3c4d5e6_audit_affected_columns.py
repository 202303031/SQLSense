"""Audit log: which columns a write changed (Phase 8, D37)

audit_log.affected_columns: [{name, action, rows_changed?, nulls_added?, new_name?, new_type?}]
for previews, confirmations and executions of writes. The log stays append-only: adding a
nullable column does not fire the row triggers, and old rows read as NULL.

Revision ID: f1a2b3c4d5e6
Revises: e5f6a7b8c9d0
Create Date: 2026-12-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, Sequence[str], None] = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_log", sa.Column("affected_columns", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("audit_log", "affected_columns")
