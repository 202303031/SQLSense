"""A user's change log as a file: CSV for spreadsheets, or plain text (D39).

Entries are oldest first, like a log. By default only changes are included (uploads, previews,
confirmations and executions of writes, rejections, undos, approvals); `kind="all"` adds reads
and questions. Times are UTC (ISO 8601).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any, Iterable

from backend.db.models import AuditLog

CHANGE_ACTIONS = ("upload", "preview", "execute", "reject", "undo", "request_approval", "approve",
                  "reject_approval", "set_role", "protect_column", "unprotect_column")
CSV_COLUMNS = ["time_utc", "action", "status", "statement_class", "table", "columns", "rows", "user", "approver",
               "note", "question", "sql", "error", "change_request_id", "datasource_id"]
MAX_ENTRIES = 100_000


def _time(t: datetime | None) -> str:
    if t is None:
        return ""
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def columns_text(cols: list[dict] | None) -> str:
    """salary: update 4 rows; rating: drop"""
    out = []
    for c in cols or []:
        s = f"{c.get('name')}: {c.get('action')}"
        if c.get("new_name"):
            s += f" -> {c['new_name']}"
        if c.get("rows_changed") is not None:
            s += f" {c['rows_changed']} rows"
        out.append(s)
    return "; ".join(out)


def _approver(a: AuditLog, emails: dict[str, str]) -> str:
    plan = a.plan_json if isinstance(a.plan_json, dict) else {}
    if plan.get("approver"):
        return plan["approver"]
    return emails.get(plan.get("approved_by") or "", plan.get("approved_by") or "")


def _note(a: AuditLog) -> str:
    plan = a.plan_json if isinstance(a.plan_json, dict) else {}
    return plan.get("note") or ""


def _sql(a: AuditLog) -> str:
    return a.final_sql_executed or a.generated_sql or ""


def _formula_safe(v: Any) -> Any:
    """A spreadsheet runs a cell starting with = + - @ (or tab/CR) as a formula; such text gets a
    leading apostrophe (user questions and SQL end up in these files)."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def to_csv(rows: Iterable[tuple[AuditLog, str]], emails: dict[str, str]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for a, email in rows:
        w.writerow([_formula_safe(v) for v in (
            _time(a.timestamp), a.action_type, a.status, a.statement_class or "", a.target_table or "",
            columns_text(a.affected_columns), "" if a.rows_affected is None else a.rows_affected, email,
            _approver(a, emails), _note(a), a.original_nl_request or "", _sql(a), a.error or "",
            a.change_request_id or "", a.datasource_id or "")])
    return buf.getvalue()


def to_text(rows: list[tuple[AuditLog, str]], emails: dict[str, str], title: str) -> str:
    lines = [f"# {title}", f"# exported {_time(datetime.now(timezone.utc))}, {len(rows)} entries, times in UTC", ""]
    for a, email in rows:
        head = [_time(a.timestamp), f"{a.action_type.upper():<16}", f"{a.status:<11}"]
        if a.statement_class:
            head.append(a.statement_class)
        if a.target_table:
            head.append(f"table={a.target_table}")
        if a.rows_affected is not None:
            head.append(f"rows={a.rows_affected}")
        if len({e for _, e in rows}) > 1:
            head.append(f"user={email}")
        approver = _approver(a, emails)
        if approver:
            head.append(f"approver={approver}")
        lines.append("  ".join(head))
        if a.affected_columns:
            lines.append(f"    columns: {columns_text(a.affected_columns)}")
        if a.original_nl_request:
            lines.append(f"    request: {a.original_nl_request}")
        sql = _sql(a)
        if sql:
            lines += ["    sql: " + sql.splitlines()[0]] + [f"         {ln}" for ln in sql.splitlines()[1:]]
        if _note(a):
            lines.append(f"    note: {_note(a)}")
        if a.error:
            lines.append(f"    error: {a.error}")
    return "\n".join(lines) + "\n"
