# SQLSense

A multi-user web app where a person asks a question in plain English against their own
database and an agent writes, validates, runs, and (if needed) repairs the SQL, then
returns the rows plus the SQL it used.

## Architecture overview

SQLSense has three layers: a React frontend, a FastAPI backend, and a LangGraph agent
that orchestrates the natural-language-to-SQL pipeline. Each user's data lives in an
isolated Postgres schema enforced at the database level.

### Data entry

1. **Upload CSVs** — each upload becomes a table in the user's private Postgres schema.
2. **Practice mode** — pre-seeded schemas (employees/departments, orders/customers, logs,
   scores) with curated questions in `backend/practice/problems.json`, plus a "paste your
   own question" box for external practice sheets.

### Data isolation model

- One Postgres role `app_owner` for migrations, one role `app_runtime` for the
  application, one role `app_readonly` for agent-issued queries.
- On registration, Postgres schema `u_{user_id}` is created.
- All CSV uploads create tables inside that schema only.
- Every agent-issued query runs in a per-request session that executes:
  ```sql
  SET LOCAL role = 'app_readonly';
  SET LOCAL search_path = 'u_{user_id}';
  SET LOCAL statement_timeout = '10s';
  ```
- `app_readonly` has `USAGE` on that one schema and `SELECT` only. No cross-schema
  grants exist, so isolation holds even if application code has a bug.

## Agent graph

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
```

- Agent nodes delegate LLM calls to a custom Litellm wrapper that implements a prioritized `model_chain`.
- If the primary provider (e.g., Gemini) returns a 503 Service Unavailable, the wrapper automatically falls back to secondary providers (e.g., Groq, Ollama) ensuring high availability and resilience.

### Agent nodes

| Node | Purpose | Calls LLM? | Writes DB? |
|------|---------|-----------|-----------|
| understand | Embed question, similarity-search tables in pgvector, return top-k | No | No |
| generate | Prompt with retrieved DDL + few-shot examples, return SQL | Yes | No |
| validate | Parse with sqlglot, reject DDL/DML, check table refs, inject LIMIT, EXPLAIN dry run | No | No |
| execute | Run SQL under read-only session | No | Read only |
| repair | Feed error + failed SQL back to model, increment attempts | Yes | No |
| answer | Package rows + SQL + explanation + telemetry | Yes (explanation) | No |
| fail | Return error naming the failure stage | No | No |

### Agent state

Defined in `backend/agent/state.py`:

| Field | Type | Set by |
|-------|------|--------|
| `question` | `str` | caller |
| `user_id` | `str` | caller |
| `datasource_id` | `str` | caller |
| `schema_name` | `str` | API layer (from JWT, never by model) |
| `relevant_tables` | `list[str]` | understand |
| `ddl_context` | `str` | understand |
| `sql` | `str \| None` | generate |
| `validated_sql` | `str \| None` | validate |
| `validation_error` | `str \| None` | validate |
| `columns` | `list[str]` | execute |
| `rows` | `list[list[Any]]` | execute |
| `row_count` | `int` | execute |
| `db_error` | `str \| None` | execute |
| `repair_attempts` | `int` | repair |
| `repair_log` | `list[dict]` | repair |
| `explanation` | `str \| None` | answer |
| `failure_stage` | `str \| None` | fail |
| `timings_ms` | `dict[str, int]` | all nodes |
| `tokens` | `dict[str, int]` | generate, repair, answer |
| `cost_usd` | `float` | generate, repair, answer |
| `trace_id` | `str` | caller |

## Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React 18 + TypeScript + Vite, TanStack Query, React Router, Zustand, Tailwind |
| Backend | Python 3.11, FastAPI, SQLAlchemy 2 + psycopg3, Alembic, Pydantic v2 |
| Agent | LangGraph, litellm (model wrapper), sqlglot (SQL parsing) |
| Storage | Postgres 16 (Docker), pgvector for schema embeddings |
| Embeddings | sentence-transformers `all-MiniLM-L6-v2` (local, no API key) |
| Observability | Langfuse (self-hosted via docker-compose) |

## Models

Selectable from `config.yaml` with zero code changes:

| Model | Provider | Notes |
|-------|----------|-------|
| `gemini/gemini-2.0-flash` | Google AI Studio (free tier) | Default |
| `groq/qwen-2.5-coder-32b` | Groq | Fallback |
| `ollama/qwen2.5-coder:7b` | Local Ollama | Optional |

## Directory structure

```
sqlsense/
  frontend/               React + Vite app
  backend/
    agent/                nodes.py, graph.py, prompts.py, state.py
    api/                  routes, deps, schemas
    db/                   models, migrations, isolation.py
    ingest/               csv_loader.py, describe.py
    practice/             problems.json, checker.py
  evals/                  run_eval.py, results/
  tools/graphify.py       Dependency graph tool
  docs/                   api-contract.md, architecture.md, graph.json, graph.mmd
  .antigravity/workflows/ edit-file.md, new-feature.md
  docker-compose.yml      Postgres + Langfuse
  config.yaml             Runtime config (model, agent, embedding, ingest)
  .env.example            Required/optional env vars
```

## Config keys (`config.yaml`)

| Key | Default | Description |
|-----|---------|-------------|
| `model.name` | `gemini/gemini-2.0-flash` | litellm model identifier |
| `model.temperature` | `0.0` | LLM temperature |
| `model.max_tokens` | `4096` | LLM max output tokens |
| `agent.top_k_tables` | `5` | Tables returned by understand node |
| `agent.max_repair_attempts` | `3` | Max repair loops |
| `agent.row_limit` | `1000` | LIMIT injected by validate |
| `agent.query_timeout_seconds` | `10` | Postgres statement_timeout |
| `embedding.model` | `all-MiniLM-L6-v2` | sentence-transformers model |
| `ingest.max_file_size_mb` | `50` | CSV upload size cap |
| `ingest.max_columns` | `200` | CSV column cap |

## Environment variables (`.env`)

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABASE_URL` | Yes | Postgres connection string |
| `JWT_SECRET` | Yes | Secret for JWT signing |
| `GOOGLE_API_KEY` | Yes | Google AI Studio API key |
| `GROQ_API_KEY` | No | Groq API key |
| `LANGFUSE_PUBLIC_KEY` | No | Langfuse public key |
| `LANGFUSE_SECRET_KEY` | No | Langfuse secret key |
| `LANGFUSE_HOST` | No | Langfuse host URL |

## API surface

Full contract defined in `docs/api-contract.md`.

| Method | Path | Summary |
|--------|------|---------|
| POST | `/api/auth/register` | Register new user |
| POST | `/api/auth/login` | Login, get JWT |
| GET | `/api/auth/me` | Current user info |
| GET | `/api/datasources` | List user's datasources |
| POST | `/api/datasources/upload` | Upload CSV |
| DELETE | `/api/datasources/{id}` | Delete datasource |
| GET | `/api/datasources/{id}/schema` | Get table schemas |
| GET | `/api/datasources/{id}/preview` | Preview table rows |
| POST | `/api/query` | Run NL→SQL query (SSE stream) |
| GET | `/api/query/history` | Query run history |
| GET | `/api/practice/problems` | List practice problems |
| GET | `/api/practice/problems/{id}` | Get problem details |
| POST | `/api/practice/problems/{id}/attempt` | Check user's SQL |

## Eval results

_To be filled in Phase 4._

| Model | Execution accuracy | Repair recovery | p50 latency | p95 latency | Avg tokens | Avg cost |
|-------|-------------------|----------------|-------------|-------------|-----------|---------|
| | | | | | | |

## Setup

```bash
cp .env.example .env      # add at least one LLM key and a JWT_SECRET
make dev                  # installs deps, starts Postgres, migrates, runs API (:8000) + web (:5173)
make test                 # test suite (fake LLM, needs `make db`)
```

Requires Python 3.12 (via `uv`), Node 20+, and Docker.

## Evaluation Results

| Model | Accuracy | Recovery Rate | p50 (ms) | p95 (ms) | Avg Tokens | Avg Cost |
|---|---|---|---|---|---|---|
| gemini/gemini-2.0-flash | 0.0% | 0.0% | 0 | 0 | 0 | $0.0000 |
