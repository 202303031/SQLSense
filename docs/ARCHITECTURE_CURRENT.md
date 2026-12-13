# SQLSense — Architecture as found (pre-v2)

Snapshot of the code on `main` at commit `542881f`, written before the v2 upgrade.
It describes what the code *does*, not what the README claims.

## Stack

| Layer | What is actually there |
|-------|------------------------|
| Frontend | React 19, TypeScript 6, Vite 8, Tailwind 3, Zustand, TanStack Query. Dev proxy `/api` → `localhost:8000`. |
| Backend | FastAPI app in `backend/main.py` (imported as `backend.main:app`). Async SQLAlchemy + psycopg 3. Alembic in `backend/alembic`. |
| Agent | LangGraph `StateGraph` in `backend/agent/graph.py`, `MemorySaver` checkpointer (in-process, lost on restart). |
| LLM | litellm via `backend/core/llm.py`; model chain from `config.yaml` (`gemini/gemini-3.1-flash-lite` → `groq/qwen/qwen3.6-27b` → `ollama/qwen2.5-coder:7b`). Nodes pass `model="gpt-4o-mini"`, which is ignored while fallback is on. |
| Embeddings | `sentence-transformers` `all-MiniLM-L6-v2`, loaded at import time of `backend/ingest/describe.py`. |
| Database | Postgres 16 + pgvector (`docker-compose.yml`). App tables in `public`; user data in schema `u_<uuid-hex>`. |
| Python deps | `backend/requirements.txt`, **no versions pinned**. |

## Entry points

- API: `uvicorn backend.main:app` from repo root (README's `api.main:app` is wrong).
- Migrations: `cd backend && alembic upgrade head` (env.py imports `db.models`, i.e. a *different* import root than the app, which uses `backend.db`).
- Eval: `python evals/run_eval.py` (uses `backend/practice/problems.json`).
- Model check: `python tools/check_models.py`.

## Data model (`backend/db/models.py`)

`users(id, email, hashed_password, schema_name)` → `datasources(id, user_id, name, table_count, row_count)` →
`query_runs(id, datasource_id, question, status, final_sql, results JSON)` and
`table_embeddings(id, datasource_id, table_name, description, embedding vector(384))`.

## Isolation model

- On register: `CREATE SCHEMA u_<id>`, `CREATE ROLE u_<id>_ro NOLOGIN`, grant USAGE + SELECT on that schema.
- Agent queries use `get_isolated_session()` → `SET LOCAL role u_<id>_ro; SET LOCAL search_path; statement_timeout 10s`.
- This works because the app connects as `app_owner` (superuser in the compose file), which can `SET ROLE` to anything.

## Request flow

```
upload CSV ──► POST /api/datasources/upload ──► inserts a datasources row ONLY (stub)
                                                 ✗ csv_loader.ingest_csv() never called
                                                 ✗ describe_table() (LLM description + embedding) never called
schema     ──► GET /api/datasources/{id}/schema ──► returns [] (stub)
query      ──► POST /api/query (SSE)
                 understand: embed question, pgvector search table_embeddings  → [] because nothing was embedded
                 generate:   LLM → SQL (prompt built inline; agent/prompts.py is unused)
                 validate:   sqlglot, SELECT/UNION only, tables ⊆ relevant_tables, inject LIMIT 1000, EXPLAIN
                 execute:    run under u_<id>_ro
                 repair:     LLM fixes SQL, ≤3 attempts → fail
                 answer:     LLM one-sentence summary
               then writes a query_runs row
```

Where the LLM is called: `agent/nodes.py` (generate, repair, answer) and `ingest/describe.py` (table description), all through `core/llm.acompletion`.

## Known defects found during discovery

| # | Defect | Evidence |
|---|--------|----------|
| 1 | App fails to import on a fresh install: SQLAlchemy 2.1 no longer installs `greenlet` | Reproduced in clean py3.12 venv |
| 2 | Unpinned deps; passlib broken with bcrypt ≥ 4.1 | Fixed in `12f44d3` |
| 3 | Upload never ingests; schema endpoint stubbed → end-to-end flow never worked | `api/datasources.py` |
| 4 | No PDF ingestion exists | Fixed in Phase 7: PDF tables and text, OCR, document answers (D33–D36) |
| 5 | compose mounts non-existent `backend/db/init.sql`; Langfuse `latest` (v3) needs ClickHouse/Redis/S3 and shares the app DB | `docker-compose.yml` |
| 6 | `credentials_exception` undefined in `api/deps.py` | NameError on token without `sub` |
| 7 | Frontend/backend contract drift: history path, `/auth/me`, `/datasources/{id}/preview`, practice paths and body | `frontend/src/api/client.ts` vs routers |
| 8 | Two import roots (`backend.db` vs `db`), duplicated `tests/` and `backend/tests/` | — |
| 9 | Delete datasource does not drop the user's table | `api/datasources.py` TODO |
| 10 | Embedding model downloaded from HuggingFace at import → app needs network to boot | `ingest/describe.py` |
| 11 | `MemorySaver` checkpointer: runs lost on restart | `agent/graph.py` |
