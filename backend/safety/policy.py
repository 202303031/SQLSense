"""What each statement class needs before it may run.

  READ                 run directly (row limit + timeout, read-only role)
  WRITE                preview (affected rows) -> explicit confirmation
  DANGEROUS (DML)      preview -> strong confirmation (type the table name)
  DDL                  admin-only by default -> preview -> confirmation
  DANGEROUS (DDL)      admin-only -> preview -> strong confirmation
  REJECTED             never runs
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.core.config import cfg
from backend.safety.classifier import Classification, StatementClass

DML_KINDS = {"insert", "update", "delete", "merge"}


@dataclass
class Policy:
    allowed: bool
    needs_preview: bool
    confirmation: str  # "none" | "confirm" | "type_table_name"
    reason: str | None = None


def decide(c: Classification, role: str) -> Policy:
    is_admin = role == "admin"
    users_can_ddl = bool(cfg("safety", "users_can_run_ddl", default=False))
    if c.statement_class == StatementClass.REJECTED:
        return Policy(False, False, "none", "; ".join(c.reasons))
    if c.statement_class == StatementClass.READ:
        return Policy(True, False, "none")
    if c.statement_class == StatementClass.WRITE:
        return Policy(True, True, "confirm")
    if c.statement_class == StatementClass.DDL:
        if not (is_admin or users_can_ddl):
            return Policy(False, False, "none", "Schema changes (DDL) are admin-only")
        return Policy(True, True, "confirm")
    # DANGEROUS
    if c.kind in DML_KINDS:
        return Policy(True, True, "type_table_name")
    if not is_admin:
        return Policy(False, False, "none", f"{c.kind.replace('_', ' ').upper()} is admin-only")
    return Policy(True, True, "type_table_name")
