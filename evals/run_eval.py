"""NL->SQL eval: run the agent on backend/practice/problems.json and score it by execution.

Each problem's tables are created in their own schema and filled with deterministic rows
(seeded from the problem id; the string literals of `gold_sql` are among the values, so
filters like `name = 'Engineering'` match something). The agent starts at `generate` with the
problem's DDL (table lookup is not part of this eval). A problem is correct when the agent's
final SQL returns the same rows as `gold_sql` on that data: same number of columns, values
compared after rounding numbers, order ignored unless `gold_sql` sorts.

Each model runs alone (no fallback chain), so the numbers belong to that model. Results go
to evals/results/<model>-<UTC time>.json and a Markdown table is printed. Nothing else is
written.

The eval needs its own database: `--db` is a superuser URL whose database name starts with
`sqlsense_eval`. It is dropped, re-created and migrated on every run. The runtime and sandbox
roles log in with the development passwords unless SQLSENSE_APP_PASSWORD /
SANDBOX_DB_PASSWORD are set, as in the tests.

    .venv/bin/python evals/run_eval.py                       # every configured model with a key
    .venv/bin/python evals/run_eval.py --model groq/openai/gpt-oss-120b
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import math
import os
import random
import re
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RESULTS = ROOT / "evals" / "results"
PROBLEMS = ROOT / "backend" / "practice" / "problems.json"
DEFAULT_DB = "postgresql+psycopg://app_owner:changeme@localhost:5433/sqlsense_eval"
ROWS_PER_TABLE = 40


# ------------------------------------------------------------------------- data and scoring

def _literals(sql: str) -> tuple[list[str], list[int]]:
    strings = re.findall(r"'((?:[^']|'')*)'", sql)
    numbers = [int(n) for n in re.findall(r"(?<![\w.'])(\d+)(?![\w.'])", re.sub(r"'(?:[^']|'')*'", "''", sql))]
    return [s.replace("''", "'") for s in strings], numbers


def seed_rows(problem: dict) -> dict[str, list[tuple]]:
    """Deterministic rows for each table of a problem."""
    rng = random.Random(problem["id"])
    strings, numbers = _literals(problem.get("gold_sql", ""))
    hi = max([100_000, *(2 * n for n in numbers)])
    out: dict[str, list[tuple]] = {}
    for t in problem["schema"]["tables"]:
        rows = []
        for i in range(1, ROWS_PER_TABLE + 1):
            row = []
            for c in t["columns"]:
                name, typ = c["name"].lower(), c["type"].lower()
                if name == "id":
                    row.append(i)
                elif name.endswith("_id"):
                    row.append(rng.randint(1, ROWS_PER_TABLE // 4))  # repeated keys: joins and groups
                elif "date" in typ or "time" in typ:
                    row.append(dt.date(2023, 1, 1) + dt.timedelta(days=rng.randint(0, 730)))
                elif typ.startswith(("int", "bigint", "smallint", "serial")):
                    row.append(rng.randint(0, hi))
                elif typ.startswith(("numeric", "decimal", "real", "double", "float")):
                    row.append(round(rng.uniform(0, hi), 2))
                elif typ.startswith("bool"):
                    row.append(rng.random() < 0.5)
                else:
                    pool = strings or [f"{name}_{k}" for k in range(5)]
                    row.append(rng.choice(pool) if rng.random() < 0.4 else f"{name}_{i}")
            rows.append(tuple(row))
        out[t["name"]] = rows
    return out


def _norm(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float, Decimal)):
        f = float(v)
        return round(f, 4) if math.isfinite(f) else str(f)
    return str(v)


def same_result(gold: list[list], got: list[list], ordered: bool) -> bool:
    if len(gold) != len(got) or (gold and len(gold[0]) != len(got[0])):
        return False
    g = [tuple(_norm(v) for v in r) for r in gold]
    a = [tuple(_norm(v) for v in r) for r in got]
    if ordered:
        return g == a
    key = lambda r: tuple((x is None, str(type(x)), str(x)) for x in r)  # noqa: E731
    return sorted(g, key=key) == sorted(a, key=key)


def _is_ordered(sql: str) -> bool:
    return bool(re.search(r"\border\s+by\b", re.sub(r"\([^()]*\)", "", sql), re.I))


def _pct(xs: list[float], p: float) -> int:
    if not xs:
        return 0
    xs = sorted(xs)
    return int(xs[min(len(xs) - 1, math.ceil(p * len(xs)) - 1)])


# ------------------------------------------------------------------------- running

async def setup_problem(problem: dict) -> dict:
    """Schema, roles and data for one problem, as the runtime role (like an upload)."""
    from sqlalchemy import text

    from backend.db.database import AsyncSessionLocal
    from backend.db.isolation import provision_user_schema

    schema = f"eval_{re.sub(r'[^a-z0-9_]', '_', problem['id'].lower())}"[:45]
    ddl = []
    async with AsyncSessionLocal() as db:
        await provision_user_schema(db, schema)
        for t in problem["schema"]["tables"]:
            cols = ", ".join(f"{c['name']} {c['type']}" for c in t["columns"])
            await db.execute(text(f"DROP TABLE IF EXISTS {schema}.{t['name']}"))
            await db.execute(text(f"CREATE TABLE {schema}.{t['name']} ({cols})"))
            ddl.append(f"CREATE TABLE {t['name']} ({cols});")
        for table, rows in seed_rows(problem).items():
            names = [c["name"] for c in next(t for t in problem["schema"]["tables"] if t["name"] == table)["columns"]]
            stmt = text(f"INSERT INTO {schema}.{table} ({', '.join(names)}) VALUES "
                        f"({', '.join(':' + n for n in names)})")
            await db.execute(stmt, [dict(zip(names, r)) for r in rows])
        await provision_user_schema(db, schema)  # again: hands the new tables to the user's roles
        await db.commit()
    return {"schema": schema, "ddl": "\n\n".join(ddl), "tables": [t["name"] for t in problem["schema"]["tables"]]}


async def run_problem(graph, problem: dict, ctx: dict) -> dict:
    from backend.safety import sandbox

    gold = await sandbox.run_read(ctx["schema"], problem["gold_sql"], 1000)
    initial = {"question": problem["prompt"], "datasource_id": "eval", "schema_name": ctx["schema"],
               "relevant_tables": ctx["tables"], "ddl_context": ctx["ddl"], "trace_id": str(uuid.uuid4())}
    start = time.monotonic()
    try:
        final = await graph.ainvoke(initial)
    except Exception as e:  # noqa: BLE001 - e.g. every attempt at the model failed
        return {"id": problem["id"], "status": "error", "error": f"{type(e).__name__}: {str(e)[:300]}",
                "ms": int((time.monotonic() - start) * 1000)}
    sql = final.get("validated_sql") or final.get("sql")
    ran = not final.get("failure_stage")
    correct = ran and same_result(gold.rows, final.get("rows") or [], _is_ordered(problem["gold_sql"]))
    return {
        "id": problem["id"], "status": "correct" if correct else "wrong" if ran else "failed",
        "sql": sql, "gold_sql": problem["gold_sql"], "repairs": final.get("repair_attempts", 0),
        "failure_stage": final.get("failure_stage"), "error": final.get("explanation") if not ran else None,
        "rows": len(final.get("rows") or []), "gold_rows": len(gold.rows),
        "ms": int((time.monotonic() - start) * 1000), "tokens": sum((final.get("tokens") or {}).values()),
        "model_used": final.get("model_used"),
    }


async def evaluate(model: str, problems: list[dict], contexts: dict[str, dict]) -> dict:
    import backend.core.llm as llm
    from backend.agent.graph import build_graph

    graph = build_graph(start_at="generate")
    results = []
    chain, llm.available_models = llm.available_models, lambda: [model]  # this model only, no fallback
    try:
        for p in problems:
            r = await run_problem(graph, p, contexts[p["id"]])
            print(f"  {model}  {p['id']}: {r['status']}" + (f" ({r.get('error')})" if r["status"] != "correct" else ""),
                  file=sys.stderr)
            results.append(r)
    finally:
        llm.available_models = chain
    n = len(results)
    scored = [r for r in results if r["status"] != "error"]
    return {
        "model": model,
        "date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "problems": n,
        "errors": n - len(scored),
        "correct": sum(r["status"] == "correct" for r in results),
        "first_try": sum(r["status"] == "correct" and r["repairs"] == 0 for r in results),
        "repaired": sum(r["status"] == "correct" and r["repairs"] > 0 for r in results),
        "ran": sum(r["status"] in ("correct", "wrong") for r in results),
        "p50_ms": _pct([r["ms"] for r in scored], 0.5),
        "p95_ms": _pct([r["ms"] for r in scored], 0.95),
        "avg_tokens": round(sum(r["tokens"] for r in scored) / len(scored)) if scored else 0,
        "results": results,
    }


def table(summaries: list[dict]) -> str:
    lines = ["| Model | Correct | First try | After repair | Ran | p50 (ms) | p95 (ms) | Avg tokens | Date |",
             "|---|---|---|---|---|---|---|---|---|"]
    for s in summaries:
        n = s["problems"]
        lines.append(f"| `{s['model']}` | {s['correct']}/{n} | {s['first_try']}/{n} | {s['repaired']}/{n} | "
                     f"{s['ran']}/{n} | {s['p50_ms']} | {s['p95_ms']} | {s['avg_tokens']} | {s['date'][:10]} |")
    return "\n".join(lines)


def write_result(summary: dict) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = summary["date"].replace(":", "").replace("-", "")[:15]
    path = RESULTS / f"{summary['model'].replace('/', '-')}-{stamp}.json"
    path.write_text(json.dumps(summary, indent=2, default=str) + "\n")
    return path


# ------------------------------------------------------------------------- database

def _as_role(url: str, role: str, password: str) -> str:
    from sqlalchemy.engine import make_url

    return make_url(url).set(username=role, password=password).render_as_string(hide_password=False)


def prepare_database(url: str) -> None:
    """Drop, create and migrate the eval database, then point the app at it. Must run before
    any backend module builds its engines."""
    import psycopg
    from sqlalchemy.engine import make_url

    u = make_url(url)
    if not (u.database or "").startswith("sqlsense_eval"):
        raise SystemExit(f"--db must name a database starting with 'sqlsense_eval' (it is dropped), not {u.database!r}")
    admin = u.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{u.database}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{u.database}"')

    from backend.core.config import (APP_ROLE, DEV_APP_PASSWORD, DEV_SANDBOX_PASSWORD, SANDBOX_RO_ROLE,
                                     SANDBOX_RW_ROLE, get_settings)

    sandbox_pw = os.environ.get("SANDBOX_DB_PASSWORD") or DEV_SANDBOX_PASSWORD
    os.environ["MIGRATION_DATABASE_URL"] = url
    os.environ["DATABASE_URL"] = _as_role(url, APP_ROLE, os.environ.get("SQLSENSE_APP_PASSWORD") or DEV_APP_PASSWORD)
    os.environ["SANDBOX_RO_URL"] = _as_role(url, SANDBOX_RO_ROLE, sandbox_pw)
    os.environ["SANDBOX_RW_URL"] = _as_role(url, SANDBOX_RW_ROLE, sandbox_pw)
    get_settings.cache_clear()

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend" / "alembic"))
    command.upgrade(cfg, "head")


async def main_async(models: list[str], problems: list[dict]) -> list[dict]:
    contexts = {p["id"]: await setup_problem(p) for p in problems}
    summaries = []
    for m in models:
        s = await evaluate(m, problems, contexts)
        print(f"  wrote {write_result(s).relative_to(ROOT)}", file=sys.stderr)
        summaries.append(s)
    return summaries


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", action="append",
                    help="model to evaluate (repeatable); default: every model in config.yaml's chain with a key")
    ap.add_argument("--db", default=os.environ.get("EVAL_DATABASE_URL", DEFAULT_DB),
                    help="superuser URL of a scratch database named sqlsense_eval* (dropped and re-created)")
    args = ap.parse_args()

    prepare_database(args.db)
    from backend.core import llm

    models = args.model or llm.available_models()
    if not models:
        print("No model to evaluate: pass --model or set a provider key (see .env.example).", file=sys.stderr)
        return 2
    problems = json.loads(PROBLEMS.read_text())
    summaries = asyncio.run(main_async(models, problems))
    print(table(summaries))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
