"""What each statement class needs before it may run, and who must approve it.

Roles, lowest to highest (D38): viewer (reads only) < editor < approver < admin.

  READ                 run directly (row limit + timeout, read-only role)
  WRITE                preview (affected rows) -> explicit confirmation
  DANGEROUS (DML)      preview -> strong confirmation (type the table name)
  DDL                  admin-only by default -> preview -> confirmation
  DANGEROUS (DDL)      admin-only -> preview -> strong confirmation
  REJECTED             never runs

A viewer may only run READ. On top of the confirmation, a change waits for an approver (an
approver or admin other than the requester) when approval_reasons() gives a reason:
its class is in approval.required_for (DANGEROUS and DDL by default) or it touches a
protected column. Admins' own changes never wait.
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.core.config import cfg
from backend.safety.classifier import Classification, StatementClass

DML_KINDS = {"insert", "update", "delete", "merge"}
ROLES = ("viewer", "editor", "approver", "admin")
LEVEL = {r: i for i, r in enumerate(ROLES)}


def level(role: str | None) -> int:
    return LEVEL.get(role or "", LEVEL["editor"])


def can_approve(role: str | None) -> bool:
    return level(role) >= LEVEL["approver"]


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
    if role == "viewer":
        return Policy(False, False, "none", "Your account can only read data (viewer)")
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


def approval_reasons(statement_class: str, role: str, columns: list[dict] | None,
                     protected: set[str]) -> list[str]:
    """Why this change must wait for an approver (empty: it need not). `columns` are the
    preview's affected columns ({name, action, ...}); `protected` the table's protected columns."""
    if role == "admin" or not cfg("approval", "enabled", default=True):
        return []
    reasons = []
    if statement_class in set(cfg("approval", "required_for", default=["DANGEROUS", "DDL"]) or []):
        reasons.append(f"{statement_class} changes need an approver")
    touched = sorted({c["name"] for c in columns or []} & protected)
    if touched:
        reasons.append("Changes protected column" + ("s " if len(touched) > 1 else " ") + ", ".join(touched))
    return reasons
