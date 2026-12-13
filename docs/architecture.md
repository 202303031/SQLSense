# SQLSense Architecture

This document is the detailed architecture reference. It is read before every file edit
(per `.antigravity/workflows/edit-file.md`). If the code and this document disagree,
that is a bug — report it and ask which is correct.

---

## Stack decisions

| Layer | Choice | Rationale |
|-------|--------|-----------|
| Frontend | React 18 + TypeScript + Vite | Fast dev loop, strong typing |
| State | Zustand (auth/session), TanStack Query (server data) | Minimal boilerplate |
| Styling | Tailwind CSS | Utility-first, matches the spec palette |
| Backend | FastAPI + Pydantic v2 | Async SSE support, strong validation |
| ORM | SQLAlchemy 2 + psycopg3 | Async support, schema-level isolation |
| Migrations | Alembic | Standard for SQLAlchemy |
| Agent | LangGraph | Stateful graph with conditional routing |
| Model wrapper | litellm | Provider-agnostic, config-driven |
| SQL parsing | sqlglot | Dialect-aware, no execution needed |
| Storage | Postgres 16 + pgvector | Schema isolation + vector similarity |
| Embeddings | sentence-transformers `all-MiniLM-L6-v2` | Local, no API key |
| Observability | Langfuse (self-hosted) | Open-source, full trace capture |

---

## Agent graph

The agent is a LangGraph `StateGraph` defined in `backend/agent/graph.py`. Every node
is a pure `(AgentState) -> dict` partial-state update.

```mermaid
graph TD
    START([question]) --> U[understand]
    U --> G[generate]
    G --> V[validate]
    V -->|ok| E[execute]
    V -->|invalid| R{repair?}
    E -->|success| A[answer]
    E -->|db error| R
    R -->|attempts < 3| G
    R -->|attempts exhausted| F[fail]
    A --> END([SSE: answer])
    F --> END2([SSE: error])
    
    %% LLM Fallback Architecture
    Nodes["Agent Nodes (generate, repair, answer)"] -.-> LLMWrap["LiteLLM Wrapper"]
    LLMWrap -.-> Chain{"Model Chain"}
    Chain -.-> P1["Primary (e.g., Gemini)"]
    Chain -.-> P2["Fallback (e.g., Groq)"]
    Chain -.-> P3["Local (e.g., Ollama)"]
```

### Node rules

- Every node is a pure `(AgentState) -> dict` partial-state update.
- No node writes to the database except `execute`.
- No node calls an LLM except `generate`, `repair`, and the explanation half of `answer`.
- `schema_name` is set once by the API layer from the JWT. No node may read or write it.
  Nothing the model outputs can influence which schema is queried.

### Routing functions

```python
def route_after_validate(s: AgentState) -> str:
    return "execute" if s["validation_error"] is None else "repair"

def route_after_execute(s: AgentState) -> str:
    return "answer" if s["db_error"] is None else "repair"

def route_after_repair(s: AgentState) -> str:
    return "generate" if s["repair_attempts"] < MAX_REPAIR_ATTEMPTS else "fail"
```

### Streaming

Stream via `app.astream_events(..., version="v2")`. Each node completion maps to an SSE
event from `docs/api-contract.md`:

| Node | SSE step |
|------|----------|
| understand | `understand` |
| generate | `generate` |
| validate | `validate` |
| execute | `execute` |
| repair | `repair` |
| answer | `answer` |
| fail | `error` |

### Node details

**understand** — Embed the question with `all-MiniLM-L6-v2`, similarity-search
table/column descriptions in pgvector, return top-k tables. Only those table DDLs go
into the generation prompt.

**generate** — Prompt with the retrieved DDL, 3 few-shot examples, and the Postgres
dialect. Return SQL only.

**validate** — Parse with sqlglot. Reject if:
- Not a single statement
- Not SELECT or WITH
- Contains any DDL/DML node
- References a table outside the retrieved set
- Has no LIMIT (inject `LIMIT 1000`)
Then `EXPLAIN` it as a dry run. Any failure routes to `repair`.

**execute** — Run under the read-only session (see Data Isolation below).

**repair** — On validation or execution failure, feed the exact error text plus the
failed SQL back to the model. Max 3 attempts, then return a clear error naming the stage.
Log every repair attempt.

**answer** — Rows + SQL + a one-sentence explanation + timing/token/cost telemetry.

---

## Data isolation model

### Postgres roles

| Role | Purpose | Privileges |
|------|---------|------------|
| owner (`app_owner`) | Migrations only (`MIGRATION_DATABASE_URL`) | Superuser; owns app tables and `audit_log` |
| `sqlsense_app` | API runtime (`DATABASE_URL`) | DML on app tables, INSERT/SELECT on `audit_log`, CREATEROLE, CREATE on the DB; not a superuser |
| `sqlsense_sandbox_ro` | Every read of user/LLM SQL | No privileges of its own; SET-only membership in each `u_<id>_ro`; read-only by default |
| `sqlsense_sandbox_rw` | Preview dry runs (rolled back) | No privileges of its own; SET-only membership in each `u_<id>_rw` |
| `u_<id>_ro` / `u_<id>_rw` | Per-user (NOLOGIN) | SELECT / ownership on the user's schema only |

Role-level limits on both sandbox roles: `statement_timeout` 60 s, `lock_timeout` 5 s,
`idle_in_transaction_session_timeout` 60 s, `temp_file_limit` 1 GB, `work_mem` 64 MB,
`CONNECTION LIMIT` 20. `set_config()` is revoked from PUBLIC, so a statement cannot reset its role.

### Per-user schema

On user registration (`backend/db/isolation.py: provision_sql`):
1. Create Postgres schema `u_<id>` and roles `u_<id>_ro`, `u_<id>_rw`
2. Give `sqlsense_app` ADMIN on both (INHERIT + SET on `_rw` only); give the sandbox roles SET on theirs
3. `_ro` gets USAGE + SELECT, `_rw` owns the tables
4. Record `schema_name = u_<id>` on the user row

### Query session

Every read of user SQL goes through `backend/safety/sandbox.py` on a sandbox connection:
```sql
SET TRANSACTION READ ONLY;
SET LOCAL ROLE u_<id>_ro;
SET LOCAL search_path = u_<id>;
SET LOCAL statement_timeout = '10s';   -- capped at the role's 60 s
SET LOCAL work_mem = '64MB';
```
Before running, every table the statement names must be one of the user's own (catalog views
such as `pg_tables` are rejected). Results are read through a server-side cursor and stop at the
row limit or `sandbox.max_result_bytes`. Confirmed writes are the one exception: they run on the
runtime connection as `u_<id>_rw` so the change, its snapshot and its audit row commit together
(DECISIONS D27).

---

## CSV ingestion pipeline

Defined in `backend/ingest/csv_loader.py`:

1. Stream-parse with pandas chunks
2. Infer types conservatively:
   - int → `bigint`
   - float → `double precision`
   - date-like → `timestamptz` (only on confident parse, else `text`)
   - everything else → `text`
3. Sanitize column names to `snake_case`
4. Create the table in the user's schema
5. `COPY` the data in
6. Generate natural-language description of each table/column with the LLM
   (`backend/ingest/describe.py`)
7. Embed descriptions into pgvector — this is what `understand` searches over

Constraints: max 50 MB file size, max 200 columns.

---

## SSE streaming protocol

`POST /api/query` returns a Server-Sent Events stream. Every event is:

```json
{"step": "...", "status": "...", "payload": {...}, "ts": "..."}
```

Steps in order: `understand` → `generate` → `validate` → `execute` → `answer`
With possible `repair` steps between `validate`/`execute` and `answer`.

See `docs/api-contract.md` for the full payload shapes.

---

## Observability

Every agent run is traced to Langfuse (self-hosted via `docker-compose.yml`).
Traces include: node timings, token counts, cost, repair attempts, and the final SQL.

Runs are also persisted to a `query_runs` table in Postgres for in-app history.

---

## Configuration

### `config.yaml`

All model and agent settings. No model-related values are hardcoded in Python.
See `README.md` for the full key table.

### `.env`

Secrets only. See `.env.example` for the full list.
See `README.md` for the full env var table.
