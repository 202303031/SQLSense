"""Load an uploaded CSV into the owner's Postgres schema."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import BinaryIO

import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from backend.core.config import cfg

IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
CHUNK_ROWS = 10_000


class IngestError(ValueError):
    pass


@dataclass
class IngestResult:
    table_name: str
    row_count: int
    columns: list[str]


def clean_identifier(raw: str, fallback: str = "col") -> str:
    """Lowercase, replace non [a-z0-9_] with _, avoid leading digits, cap at 63 chars."""
    name = re.sub(r"[^a-z0-9_]", "_", str(raw).strip().lower())
    name = re.sub(r"_+", "_", name).strip("_") or fallback
    if name[0].isdigit():
        name = f"{fallback}_{name}"
    return name[:63]


def dedupe_columns(cols: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for c in cols:
        base = clean_identifier(c)
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(base if n == 0 else f"{base}_{n + 1}"[:63])
    return out


def assert_identifier(name: str) -> str:
    if not IDENT_RE.match(name):
        raise IngestError(f"Unsafe identifier: {name!r}")
    return name


async def unique_table_name(engine: AsyncEngine, schema_name: str, wanted: str) -> str:
    base = clean_identifier(wanted, fallback="t")
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"),
            {"s": schema_name},
        )
        existing = {r[0] for r in rows}
    name, i = base, 2
    while name in existing:
        name = f"{base[:58]}_{i}"
        i += 1
    return name


async def ingest_csv(fileobj: BinaryIO, table_name: str, schema_name: str, engine: AsyncEngine,
                     read_options: dict | None = None) -> IngestResult:
    """Stream the CSV into `schema_name.table_name` in chunks, inside one transaction.
    `read_options` go to pandas.read_csv (e.g. thousands="," for tables read from a PDF)."""
    assert_identifier(schema_name)
    assert_identifier(table_name)
    max_cols = int(cfg("ingest", "max_columns", default=200))

    try:
        reader = pd.read_csv(fileobj, chunksize=CHUNK_ROWS, **(read_options or {}))
        first = next(reader)
    except (pd.errors.EmptyDataError, StopIteration):
        raise IngestError("The CSV file is empty")
    except (pd.errors.ParserError, UnicodeDecodeError) as e:
        raise IngestError(f"Could not parse CSV: {e}")

    if len(first.columns) > max_cols:
        raise IngestError(f"CSV has {len(first.columns)} columns; the limit is {max_cols}")
    columns = dedupe_columns(list(first.columns))

    total = 0

    def write(sync_conn) -> None:
        nonlocal total
        chunk, if_exists = first, "fail"
        while chunk is not None:
            chunk.columns = columns
            chunk.to_sql(table_name, sync_conn, schema=schema_name, if_exists=if_exists,
                         index=False, method="multi", chunksize=1000)
            total += len(chunk)
            if_exists = "append"
            chunk = next(reader, None)

    async with engine.begin() as conn:
        await conn.run_sync(write)

    return IngestResult(table_name=table_name, row_count=total, columns=columns)
