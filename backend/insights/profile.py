"""Column-level profile of a table: the basis for change detection and the quality score.

One aggregate query per table. Tables above `PROFILE_SAMPLE_ROWS` are profiled on a
TABLESAMPLE (flagged `sampled: true`), so counts are estimates there.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

NUMERIC = {"smallint", "integer", "bigint", "numeric", "real", "double precision", "decimal"}
TEMPORAL = {"date", "timestamp without time zone", "timestamp with time zone"}
NO_EQUALITY = {"json", "xml", "point", "line", "lseg", "box", "path", "polygon", "circle"}  # no DISTINCT
PROFILE_SAMPLE_ROWS = 1_000_000


def _f(v: Any) -> Any:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return str(v)


async def profile_table(s: AsyncSession, qualified: str, columns: list[dict]) -> dict[str, Any]:
    total = int((await s.execute(text(f"SELECT count(*) FROM {qualified}"))).scalar() or 0)
    sampled = total > PROFILE_SAMPLE_ROWS
    src = f"{qualified} TABLESAMPLE SYSTEM ({max(PROFILE_SAMPLE_ROWS / total * 100, 0.01):.4f})" if sampled else qualified

    comparable = all(c["type"] not in NO_EQUALITY for c in columns)
    exprs = ["count(*) AS n", "count(*) - count(DISTINCT t.*) AS dup_rows" if comparable else "NULL AS dup_rows"]
    for i, c in enumerate(columns):
        q = '"' + c["name"].replace('"', '""') + '"'
        exprs += [f"count({q}) AS nn_{i}",
                  f"count(DISTINCT {q}) AS d_{i}" if c["type"] not in NO_EQUALITY else f"NULL AS d_{i}"]
        if c["type"] in NUMERIC or c["type"] in TEMPORAL:
            exprs += [f"min({q}) AS mn_{i}", f"max({q}) AS mx_{i}"]
        if c["type"] in NUMERIC:
            exprs += [f"avg({q}) AS av_{i}"]
    row = (await s.execute(text(f"SELECT {', '.join(exprs)} FROM {src} t"))).mappings().one()
    n = int(row["n"] or 0)

    cols: dict[str, Any] = {}
    for i, c in enumerate(columns):
        nn = int(row[f"nn_{i}"] or 0)
        d = None if row[f"d_{i}"] is None else int(row[f"d_{i}"])
        cols[c["name"]] = {
            "type": c["type"],
            "null_rate": round(1 - nn / n, 4) if n else 0.0,
            "distinct": d,
            "unique": d is not None and n > 0 and d == n and nn == n,
            "min": _f(row.get(f"mn_{i}")), "max": _f(row.get(f"mx_{i}")), "mean": _f(row.get(f"av_{i}")),
        }
    dup = int(row["dup_rows"] or 0)  # 0 when not computable (columns without equality)
    return {
        "row_count": total, "sampled": sampled, "duplicate_rows": dup, "columns": cols,
        "quality_score": quality_score(n, dup, cols),
    }


def quality_score(n: int, dup: int, cols: dict[str, Any]) -> int:
    """0-100. Penalises missing values, duplicate rows and constant columns. A rough guide, not a grade."""
    if n == 0 or not cols:
        return 0
    avg_null = sum(c["null_rate"] for c in cols.values()) / len(cols)
    constant = sum(1 for c in cols.values() if c["distinct"] is not None and c["distinct"] <= 1) / len(cols)
    score = 100 - 50 * avg_null - 30 * (dup / n) - 20 * constant
    return max(0, min(100, round(score)))
