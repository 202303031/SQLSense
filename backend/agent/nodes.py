import time
import json
from typing import Dict, Any, List
from backend.core.llm import acompletion
import sqlglot
import sqlglot.expressions as exp
from sqlalchemy import text
from sqlalchemy.future import select

from backend.agent.state import AgentState
from backend.db.database import AsyncSessionLocal
from backend.db.models import TableEmbedding
from backend.db.isolation import get_isolated_session
from backend.ingest.describe import embedder

# Use the config model or fallback
MODEL = "gpt-4o-mini"
MAX_ROWS_CONTEXT = 5

async def get_table_ddl(schema_name: str, table_names: List[str]) -> str:
    if not table_names:
        return ""
    
    async with AsyncSessionLocal() as db:
        # Get columns for these tables
        query = text(f"""
            SELECT table_name, column_name, data_type 
            FROM information_schema.columns 
            WHERE table_schema = '{schema_name}' AND table_name = ANY(:tables)
        """)
        result = await db.execute(query, {"tables": table_names})
        rows = result.fetchall()
        
    tables_map = {}
    for r in rows:
        tname = r[0]
        cname = r[1]
        ctype = r[2]
        if tname not in tables_map:
            tables_map[tname] = []
        tables_map[tname].append(f"{cname} {ctype}")
        
    ddl_blocks = []
    for tname, cols in tables_map.items():
        ddl_blocks.append(f"CREATE TABLE {tname} (\n  " + ",\n  ".join(cols) + "\n);")
        
    return "\n\n".join(ddl_blocks)


async def understand(state: AgentState) -> dict:
    question = state["question"]
    datasource_id = state["datasource_id"]
    schema_name = state["schema_name"]
    
    start_time = time.time()
    
    # 1. Embed question
    q_emb = embedder.encode(question).tolist()
    
    # 2. Similarity search in pgvector
    async with AsyncSessionLocal() as db:
        # Get top 5 relevant tables
        stmt = select(TableEmbedding).where(TableEmbedding.datasource_id == datasource_id).order_by(
            TableEmbedding.embedding.cosine_distance(q_emb)
        ).limit(5)
        
        result = await db.execute(stmt)
        tables = result.scalars().all()
        
    relevant_tables = [t.table_name for t in tables]
    
    # 3. Get DDL
    ddl_context = await get_table_ddl(schema_name, relevant_tables)
    
    ms = int((time.time() - start_time) * 1000)
    
    return {
        "relevant_tables": relevant_tables,
        "ddl_context": ddl_context,
        "timings_ms": {"understand": ms}
    }


async def generate(state: AgentState) -> dict:
    start_time = time.time()
    
    prompt = f"""You are a PostgreSQL expert. Write a SQL query to answer the user's question.
    
Schema:
{state['ddl_context']}

Question: {state['question']}

Return ONLY valid PostgreSQL code. Do not wrap in ```sql markdown tags. Just the raw SQL string.
"""
    
    response = await acompletion(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1
    )
    
    sql = response.choices[0].message.content.strip()
    
    # Clean markdown if the model hallucinates it
    if sql.startswith("```sql"):
        sql = sql[6:]
    if sql.startswith("```"):
        sql = sql[3:]
    if sql.endswith("```"):
        sql = sql[:-3]
    sql = sql.strip()
    
    ms = int((time.time() - start_time) * 1000)
    tokens = response.usage.total_tokens
    
    return {
        "sql": sql, 
        "validation_error": None, 
        "db_error": None,
        "model_used": getattr(response, "_meta_model_used", None),
        "timings_ms": state.get("timings_ms", {}) | {"generate": ms},
        "tokens": state.get("tokens", {}) | {"generate": tokens}
    }


async def validate(state: AgentState) -> dict:
    start_time = time.time()
    sql = state["sql"]
    
    try:
        # Parse using Postgres dialect
        parsed = sqlglot.parse_one(sql, read="postgres")
        
        # 1. Reject DDL/DML
        if not isinstance(parsed, (exp.Select, exp.Union)):
            raise ValueError("Query must be a SELECT statement.")
            
        # 2. Check table references
        used_tables = set(t.name for t in parsed.find_all(exp.Table))
        allowed_tables = set(state["relevant_tables"])
        
        for t in used_tables:
            if t not in allowed_tables:
                # We can be lenient, or strict. The prompt says "references a table outside the retrieved set".
                # But sometimes LLM might use CTEs which show up as tables. 
                # Let's just be careful. A CTE is usually registered in CTE scope. 
                # For safety, if a table is not allowed, we just flag it.
                # Actually, CTEs in sqlglot are aliased. We will just check if `t` is in the known schema tables.
                # If they select from a table not in allowed_tables, we throw.
                raise ValueError(f"Table '{t}' is not in the allowed relevant tables list: {list(allowed_tables)}")
                
        # 3. Inject LIMIT
        if not parsed.args.get("limit"):
            parsed = parsed.limit(1000)
            
        validated_sql = parsed.sql(dialect="postgres")
        
        # 4. EXPLAIN dry run
        session = await get_isolated_session(state["schema_name"])
        try:
            await session.execute(text(f"EXPLAIN {validated_sql}"))
        except Exception as db_err:
            raise ValueError(f"Database validation failed: {str(db_err)}")
        finally:
            await session.close()
            
        ms = int((time.time() - start_time) * 1000)
        return {
            "validated_sql": validated_sql,
            "validation_error": None,
            "timings_ms": state.get("timings_ms", {}) | {"validate": ms}
        }
        
    except Exception as e:
        ms = int((time.time() - start_time) * 1000)
        return {
            "validation_error": str(e),
            "timings_ms": state.get("timings_ms", {}) | {"validate": ms}
        }


async def execute(state: AgentState) -> dict:
    start_time = time.time()
    sql = state["validated_sql"]
    schema_name = state["schema_name"]
    
    session = await get_isolated_session(schema_name)
    try:
        result = await session.execute(text(sql))
        columns = list(result.keys())
        rows = [list(r) for r in result.fetchall()]
        
        ms = int((time.time() - start_time) * 1000)
        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "db_error": None,
            "timings_ms": state.get("timings_ms", {}) | {"execute": ms}
        }
    except Exception as e:
        ms = int((time.time() - start_time) * 1000)
        return {
            "db_error": str(e),
            "timings_ms": state.get("timings_ms", {}) | {"execute": ms}
        }
    finally:
        await session.close()


async def repair(state: AgentState) -> dict:
    start_time = time.time()
    
    error_msg = state.get("validation_error") or state.get("db_error")
    prev_sql = state.get("validated_sql") or state.get("sql")
    
    prompt = f"""You are a PostgreSQL expert. The user's query failed.
    
Question: {state['question']}
Schema:
{state['ddl_context']}

Previous SQL:
```sql
{prev_sql}
```

Error: {error_msg}

Please provide the corrected SQL. Return ONLY valid PostgreSQL code. Do not wrap in ```sql markdown tags. Just the raw SQL string.
"""
    
    response = await acompletion(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1
    )
    
    sql = response.choices[0].message.content.strip()
    
    # Clean markdown
    if sql.startswith("```sql"): sql = sql[6:]
    if sql.startswith("```"): sql = sql[3:]
    if sql.endswith("```"): sql = sql[:-3]
    sql = sql.strip()
    
    ms = int((time.time() - start_time) * 1000)
    tokens = response.usage.total_tokens
    
    repair_attempt = state.get("repair_attempts", 0) + 1
    
    log_entry = {
        "attempt": repair_attempt,
        "stage": "validate" if state.get("validation_error") else "execute",
        "error": error_msg,
        "previous_sql": prev_sql,
        "new_sql": sql
    }
    
    repair_logs = state.get("repair_log", []) + [log_entry]
    
    return {
        "sql": sql,
        "repair_attempts": repair_attempt,
        "repair_log": repair_logs,
        "validation_error": None,
        "db_error": None,
        "model_used": getattr(response, "_meta_model_used", None),
        "timings_ms": state.get("timings_ms", {}) | {f"repair_{repair_attempt}": ms},
        "tokens": state.get("tokens", {}) | {f"repair_{repair_attempt}": tokens}
    }


async def answer(state: AgentState) -> dict:
    start_time = time.time()
    
    sample_rows = state.get("rows", [])[:MAX_ROWS_CONTEXT]
    
    prompt = f"""The user asked: {state['question']}
    
The query returned {state.get('row_count', 0)} rows. Here is a sample:
Columns: {state.get('columns', [])}
Rows: {sample_rows}

Write a single brief, helpful sentence summarizing the answer to the user's question. Do not include markdown or code.
"""

    response = await acompletion(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3
    )
    
    explanation = response.choices[0].message.content.strip()
    
    ms = int((time.time() - start_time) * 1000)
    tokens = response.usage.total_tokens
    
    return {
        "explanation": explanation,
        "failure_stage": None,
        "model_used": getattr(response, "_meta_model_used", None),
        "timings_ms": state.get("timings_ms", {}) | {"answer": ms},
        "tokens": state.get("tokens", {}) | {"answer": tokens}
    }


async def fail(state: AgentState) -> dict:
    # We reached MAX_REPAIR_ATTEMPTS
    stage = "validate" if state.get("validation_error") else "execute"
    return {
        "failure_stage": stage,
        "explanation": f"I couldn't generate a valid query after multiple attempts. The last error was in the {stage} stage."
    }
