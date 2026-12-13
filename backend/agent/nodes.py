import time
from typing import List

import sqlglot
import sqlglot.expressions as exp
from sqlalchemy import select, text

from backend.agent.state import AgentState
from backend.core.config import cfg
from backend.core.llm import acompletion, text_of, tokens_of
from backend.db.database import AsyncSessionLocal
from backend.db.models import TableEmbedding
from backend.ingest.describe import embed
from backend.safety import sandbox
from backend.safety.classifier import StatementClass, classify
from backend.safety.errors import TooBusy
from backend.safety.sandbox import user_sql

MAX_ROWS_CONTEXT = 5


def _ms(start: float) -> int:
    return int((time.time() - start) * 1000)


def _strip_fences(sql: str) -> str:
    sql = sql.strip()
    if sql.startswith("```"):
        sql = sql.split("\n", 1)[1] if "\n" in sql else sql[3:]
    if sql.endswith("```"):
        sql = sql[:-3]
    return sql.strip().rstrip(";").strip()


async def get_table_ddl(schema_name: str, table_names: List[str]) -> str:
    if not table_names:
        return ""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            text("""
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = :schema AND table_name = ANY(:tables)
                ORDER BY table_name, ordinal_position
            """),
            {"schema": schema_name, "tables": table_names},
        )
        rows = result.fetchall()
    tables: dict[str, list[str]] = {}
    for tname, cname, ctype in rows:
        tables.setdefault(tname, []).append(f"{cname} {ctype}")
    return "\n\n".join(
        f"CREATE TABLE {t} (\n  " + ",\n  ".join(cols) + "\n);" for t, cols in tables.items()
    )


async def understand(state: AgentState) -> dict:
    start = time.time()
    top_k = int(cfg("agent", "top_k_tables", default=5))
    async with AsyncSessionLocal() as db:
        base = select(TableEmbedding).where(TableEmbedding.datasource_id == state["datasource_id"])
        q_emb = embed(state["question"])
        has_vectors = q_emb is not None and (
            await db.execute(base.where(TableEmbedding.embedding.is_not(None)).limit(1))
        ).first()
        if has_vectors:
            stmt = base.order_by(TableEmbedding.embedding.cosine_distance(q_emb)).limit(top_k)
        else:  # no embeddings (offline model or old rows): use every table in the datasource
            stmt = base.limit(top_k)
        tables = (await db.execute(stmt)).scalars().all()

    relevant = [t.table_name for t in tables]
    return {
        "relevant_tables": relevant,
        "ddl_context": await get_table_ddl(state["schema_name"], relevant),
        "repair_attempts": 0,
        "timings_ms": {"understand": _ms(start)},
        "tokens": {},
    }


async def generate(state: AgentState) -> dict:
    start = time.time()
    prompt = f"""You are a PostgreSQL expert. Write one SQL query that answers the user's question.

Schema:
{state['ddl_context']}

Question: {state['question']}

Return only the raw PostgreSQL query, no markdown and no explanation."""
    resp = await acompletion(messages=[{"role": "user", "content": prompt}], temperature=0.1)
    return {
        "sql": _strip_fences(text_of(resp)),
        "validation_error": None,
        "db_error": None,
        "model_used": getattr(resp, "_meta_model_used", None),
        "timings_ms": state.get("timings_ms", {}) | {"generate": _ms(start)},
        "tokens": state.get("tokens", {}) | {"generate": tokens_of(resp)},
    }


async def validate(state: AgentState) -> dict:
    start = time.time()
    try:
        verdict = classify(state["sql"])
        if verdict.statement_class != StatementClass.READ:
            reason = "; ".join(verdict.reasons) or f"{verdict.statement_class.value} statement"
            raise ValueError(f"Only read-only queries can run here ({reason}).")
        parsed = sqlglot.parse_one(verdict.sql, read="postgres")

        cte_names = {c.alias_or_name for c in parsed.find_all(exp.CTE)}
        allowed = set(state.get("relevant_tables", []))
        for t in parsed.find_all(exp.Table):
            if t.name not in allowed and t.name not in cte_names:
                raise ValueError(f"Table '{t.name}' does not exist. Available tables: {sorted(allowed)}")

        if isinstance(parsed, exp.Select) and not parsed.args.get("limit"):
            parsed = parsed.limit(int(cfg("agent", "row_limit", default=1000)))
        validated_sql = parsed.sql(dialect="postgres")

        async with sandbox.ro_session(state["schema_name"]) as session:
            await sandbox.check_tables(session, state["schema_name"], verdict)  # own tables only
            try:
                await session.execute(user_sql(f"EXPLAIN {validated_sql}"))
            except Exception as db_err:
                raise ValueError(f"Database validation failed: {getattr(db_err, 'orig', db_err)}")

        return {"validated_sql": validated_sql, "validation_error": None,
                "timings_ms": state.get("timings_ms", {}) | {"validate": _ms(start)}}
    except TooBusy:
        raise  # not the query's fault: no point asking the model to repair it
    except Exception as e:
        return {"validation_error": str(e), "last_error_stage": "validate",
                "timings_ms": state.get("timings_ms", {}) | {"validate": _ms(start)}}


async def execute(state: AgentState) -> dict:
    start = time.time()
    try:
        # Streamed with the row and byte caps, whatever the query's shape (UNION, CTE, ...).
        out = await sandbox.run_read(state["schema_name"], state["validated_sql"],
                                     int(cfg("agent", "row_limit", default=1000)))
        return {"columns": out.columns, "rows": out.rows, "row_count": len(out.rows), "db_error": None,
                "truncated": out.truncated, "truncated_reason": out.truncated_reason,
                "timings_ms": state.get("timings_ms", {}) | {"execute": _ms(start)}}
    except TooBusy:
        raise
    except Exception as e:
        return {"db_error": str(getattr(e, "orig", e)), "last_error_stage": "execute",
                "timings_ms": state.get("timings_ms", {}) | {"execute": _ms(start)}}


async def repair(state: AgentState) -> dict:
    start = time.time()
    error_msg = state.get("validation_error") or state.get("db_error")
    prev_sql = state.get("validated_sql") or state.get("sql")
    prompt = f"""You are a PostgreSQL expert. A query failed. Fix it.

Question: {state['question']}

Schema:
{state['ddl_context']}

Failed SQL:
{prev_sql}

Error: {error_msg}

Return only the corrected raw PostgreSQL query, no markdown."""
    resp = await acompletion(messages=[{"role": "user", "content": prompt}], temperature=0.1)
    sql = _strip_fences(text_of(resp))
    attempt = state.get("repair_attempts", 0) + 1
    return {
        "sql": sql,
        "validated_sql": None,
        "repair_attempts": attempt,
        "repair_log": state.get("repair_log", []) + [{
            "attempt": attempt, "stage": state.get("last_error_stage"), "error": error_msg,
            "previous_sql": prev_sql, "new_sql": sql,
        }],
        "validation_error": None,
        "db_error": None,
        "model_used": getattr(resp, "_meta_model_used", None),
        "timings_ms": state.get("timings_ms", {}) | {f"repair_{attempt}": _ms(start)},
        "tokens": state.get("tokens", {}) | {f"repair_{attempt}": tokens_of(resp)},
    }


async def answer(state: AgentState) -> dict:
    start = time.time()
    prompt = f"""The user asked: {state['question']}

The query returned {state.get('row_count', 0)} rows. Sample:
Columns: {state.get('columns', [])}
Rows: {state.get('rows', [])[:MAX_ROWS_CONTEXT]}

Write one short sentence answering the question. No markdown or code."""
    try:
        resp = await acompletion(messages=[{"role": "user", "content": prompt}], temperature=0.3)
        explanation, tokens = text_of(resp), tokens_of(resp)
    except Exception:  # the rows are the answer; a missing summary must not fail the run
        explanation, tokens = f"The query returned {state.get('row_count', 0)} rows.", 0
    return {
        "explanation": explanation,
        "failure_stage": None,
        "timings_ms": state.get("timings_ms", {}) | {"answer": _ms(start)},
        "tokens": state.get("tokens", {}) | {"answer": tokens},
    }


async def fail(state: AgentState) -> dict:
    stage = state.get("last_error_stage") or "unknown"
    err = state.get("validation_error") or state.get("db_error") or ""
    return {
        "failure_stage": stage,
        "explanation": f"I couldn't produce a working query after {state.get('repair_attempts', 0)} repair attempts. "
                       f"Last error ({stage}): {err}",
    }
