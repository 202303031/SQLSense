"""Which columns a write changes, and how (D37).

columns_of(c, table_columns)   from the statement alone: the columns an UPDATE sets, an INSERT
                               fills, an ALTER adds/drops/renames/retypes; every column for
                               DELETE, TRUNCATE and DROP TABLE.
measure(session, c, impacts, …) for a plain UPDATE (no FROM), one read-only query on the
                               sandbox: per column, how many rows really change and how many
                               values become NULL, and a sample of rows with each new value
                               next to the old one. Other kinds get the affected row count.

The expressions measured are the statement's own SET expressions, so they already passed the
classifier's function allowlist and table checks; they run on the user's read-only role.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import sqlglot
import sqlglot.expressions as exp

from backend.safety.classifier import Classification

NEW_PREFIX = "__sqlsense_new_"


@dataclass
class ColumnImpact:
    name: str
    action: str                      # update | insert | delete | drop | add | rename | retype | alter | merge
    expression: str | None = None    # UPDATE: the SET expression
    new_name: str | None = None      # rename
    new_type: str | None = None      # add, retype
    rows_changed: int | None = None  # rows whose value changes (delete/insert/drop: rows affected)
    nulls_added: int | None = None   # UPDATE: non-NULL values that become NULL

    def to_json(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _parse(c: Classification) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(c.sql, read="postgres")
    except sqlglot.errors.ParseError:
        return None


def is_plain_update(node: exp.Expression | None) -> bool:
    return isinstance(node, exp.Update) and not (node.args.get("from") or node.args.get("from_")) \
        and not node.args.get("joins")


def columns_of(c: Classification, table_columns: list[str]) -> list[ColumnImpact]:
    node = _parse(c)
    every = lambda action: [ColumnImpact(col, action) for col in table_columns]  # noqa: E731
    if c.kind in ("delete", "truncate"):
        return every("delete")
    if c.kind == "drop_table":
        return every("drop")
    if c.kind == "merge":
        return every("merge")
    if isinstance(node, exp.Update):
        return [ColumnImpact(e.this.name, "update", expression=e.expression.sql(dialect="postgres"))
                for e in node.expressions if isinstance(e, exp.EQ) and isinstance(e.this, exp.Column)]
    if isinstance(node, exp.Insert):
        named = [i.name for i in node.this.expressions] if isinstance(node.this, exp.Schema) else table_columns
        return [ColumnImpact(col, "insert") for col in named]
    if isinstance(node, exp.Alter):
        out = []
        for a in node.args.get("actions") or []:
            if isinstance(a, exp.ColumnDef):
                kind = a.args.get("kind")
                out.append(ColumnImpact(a.name, "add", new_type=kind.sql(dialect="postgres") if kind else None))
            elif isinstance(a, exp.Drop) and str(a.args.get("kind") or "").upper() == "COLUMN":
                out += [ColumnImpact(t.name, "drop") for t in a.args.get("tables") or []]
            elif isinstance(a, exp.RenameColumn):
                out.append(ColumnImpact(a.this.name, "rename", new_name=a.args["to"].name))
            elif isinstance(a, exp.AlterColumn):
                dtype = a.args.get("dtype")
                out.append(ColumnImpact(a.this.name, "retype" if dtype else "alter",
                                        new_type=dtype.sql(dialect="postgres") if dtype else None))
        return out
    return []


async def measure(session, c: Classification, impacts: list[ColumnImpact], table: str, affected: int,
                  sample_rows: int) -> dict[str, Any] | None:
    """Fill rows_changed / nulls_added, and return a sample {columns, rows, after: {col: [new values]}}
    for a plain UPDATE (None otherwise). Runs one SELECT in `session` (the user's read-only scope)."""
    from backend.safety.sandbox import user_sql

    if c.kind != "update" or not is_plain_update(_parse(c)):
        if c.kind in ("delete", "truncate", "drop_table", "insert", "merge"):  # whole rows: every column
            for i in impacts:
                i.rows_changed = affected
        return None
    updates = [i for i in impacts if i.action == "update" and i.expression]
    if not updates:
        return None
    where = f" WHERE {c.where_sql}" if c.where_sql else ""
    counts = ", ".join(
        f"count(*) FILTER (WHERE {_q(i.name)} IS DISTINCT FROM ({i.expression})), "
        f"count(*) FILTER (WHERE {_q(i.name)} IS NOT NULL AND ({i.expression}) IS NULL)" for i in updates)
    row = (await session.execute(user_sql(f"SELECT {counts} FROM {_q(table)}{where}"))).one()
    for n, i in enumerate(updates):
        i.rows_changed, i.nulls_added = int(row[2 * n]), int(row[2 * n + 1])

    news = ", ".join(f"({i.expression}) AS {_q(NEW_PREFIX + str(n))}" for n, i in enumerate(updates))
    r = await session.execute(user_sql(f"SELECT *, {news} FROM {_q(table)}{where} LIMIT {int(sample_rows)}"))
    keys = list(r.keys())
    rows = [list(x) for x in r.fetchall()]
    width = len(keys) - len(updates)
    return {"columns": keys[:width], "rows": [x[:width] for x in rows],
            "after": {i.name: [x[width + n] for x in rows] for n, i in enumerate(updates)}}
