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
2. **Upload PDFs** — one datasource per PDF: each table in it becomes a table
   (`<name>_p<page>_<n>`), and the text outside the tables is stored in passages that
   questions can be answered from, with page citations. Scanned pages are read with OCR
   (Tesseract) when it is installed, as text only. Parsing runs in a separate process with a
   timeout and resource limits (`backend/ingest/pdf_extract.py`).
3. **Practice mode** — pre-seeded schemas (employees/departments, orders/customers, logs,
   scores) with curated questions in `backend/practice/problems.json`, plus a "paste your
   own question" box for external practice sheets.

### Data isolation model

- On registration, Postgres schema `u_{user_id}` is created with two NOLOGIN roles:
  `u_{user_id}_ro` (SELECT) and `u_{user_id}_rw` (owns the tables). No role has any privilege
  on another user's schema, so isolation holds even if application code has a bug.
- All CSV and PDF uploads create tables inside that schema only. PDF text passages live in the
  app table `document_chunks`, which only the API runtime can read (user SQL cannot name it).
- User and LLM SQL never runs on the app's own connection. Reads run on the
  `sqlsense_sandbox_ro` login role and preview dry runs on `sqlsense_sandbox_rw`; inside the
  transaction they switch to the user's role (`backend/safety/sandbox.py`). Leaving that role
  lands in a role that can read nothing. The database caps timeouts, temp files and memory for
  those roles; results are streamed with row and byte caps.
- Only allowlisted functions may be called, and only the user's own tables may be named.

### Database roles

| Login role | Used by | Can |
|---|---|---|
| owner (e.g. `app_owner`, superuser) | `make migrate` via `MIGRATION_DATABASE_URL` | everything; owns the app tables and the audit log |
| `sqlsense_app` | the API (`DATABASE_URL`) | DML on app tables, INSERT/SELECT on `audit_log`, create user schemas and roles; **not** a superuser |
| `sqlsense_sandbox_ro` | every read of user SQL | nothing itself; may switch to a user's `_ro` role; read-only, 60 s / 1 GB temp limits |
| `sqlsense_sandbox_rw` | preview dry runs (rolled back) | nothing itself; may switch to a user's `_rw` role |

Migration `d1e2f3a4b5c6` (PostgreSQL 16+) creates the three roles with the passwords in
`SQLSENSE_APP_PASSWORD` and `SANDBOX_DB_PASSWORD` (development defaults if unset). The sandbox
URLs are derived from `DATABASE_URL`, so normally you only set:

```bash
MIGRATION_DATABASE_URL=postgresql+psycopg://app_owner:changeme@localhost:5433/sqlsense
DATABASE_URL=postgresql+psycopg://sqlsense_app:<SQLSENSE_APP_PASSWORD>@localhost:5433/sqlsense
```

An existing `.env` whose `DATABASE_URL` is still the owner keeps working after `make migrate`,
but the API logs a warning and `/health` shows `runtime_superuser: true` until you switch it.
See `docs/DECISIONS.md` D23–D27.

## Agent graph

```mermaid
graph TD
    START([question]) --> U[understand]
    U -->|tables| G[generate]
    U -->|PDF text| D[answer_document]
    D --> END3([SSE: answer, kind document])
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
| understand | Embed question, similarity-search tables and PDF passages in pgvector, return top-k and the route (SQL or document) | No | No |
| generate | Prompt with retrieved DDL + few-shot examples, return SQL | Yes | No |
| validate | Parse with sqlglot, reject DDL/DML, check table refs, inject LIMIT, EXPLAIN dry run | No | No |
| execute | Run SQL under read-only session | No | Read only |
| repair | Feed error + failed SQL back to model, increment attempts | Yes | No |
| answer | Package rows + SQL + explanation + telemetry | Yes (explanation) | No |
| answer_document | Answer from the PDF passages with page citations; without an LLM the passages are the answer | Yes | No |
| fail | Return error naming the failure stage | No | No |

### Agent state

Defined in `backend/agent/state.py`:

| Field | Type | Set by |
|-------|------|--------|
| `question` | `str` | caller |
| `datasource_id` | `str` | caller |
| `schema_name` | `str` | API layer (from the user's DB row, never by the model) |
| `relevant_tables` | `list[str]` | understand |
| `ddl_context` | `str` | understand |
| `route` | `str` (`sql` \| `document`) | understand |
| `passages` | `list[dict]` | understand (document route) |
| `sql` | `str \| None` | generate, repair |
| `validated_sql` | `str \| None` | validate |
| `validation_error` | `str \| None` | validate |
| `columns` | `list[str]` | execute |
| `rows` | `list[list[Any]]` | execute |
| `row_count` | `int` | execute |
| `truncated` | `bool` | execute (row/byte/cell caps) |
| `truncated_reason` | `str \| None` | execute |
| `db_error` | `str \| None` | execute |
| `last_error_stage` | `str \| None` | validate, execute |
| `repair_attempts` | `int` | repair |
| `repair_log` | `list[dict]` | repair |
| `explanation` | `str \| None` | answer, answer_document, fail |
| `sources` | `list[dict]` | answer_document |
| `failure_stage` | `str \| None` | fail |
| `model_used` | `str \| None` | generate, repair |
| `timings_ms` | `dict[str, int]` | all nodes |
| `tokens` | `dict[str, int]` | generate, repair, answer |
| `trace_id` | `str` | caller |

## Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React 19 + TypeScript + Vite, TanStack Query, React Router, Zustand, Tailwind, Vitest |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 + psycopg3, Alembic, Pydantic v2 |
| Agent | LangGraph, litellm (model wrapper), sqlglot (SQL parsing) |
| Storage | Postgres 16 (Docker), pgvector for schema embeddings |
| PDFs | pdfplumber (tables, text), pytesseract + Tesseract for scanned pages (optional) |
| Embeddings | sentence-transformers `all-MiniLM-L6-v2`, saved once to `models/` by `make models` (local, no API key, no download at runtime) |
| Observability | Audit log in Postgres (`/api/history`), `/health`, LLM fallback logs |

## Models

`llm.model_chain` in `config.yaml` is tried in order; a model whose provider key is not set is
skipped, and transient errors (429, 5xx, timeouts) move on to the next one. Check the names
against the live providers with `make check-models`.

| Model | Provider | Key |
|-------|----------|-----|
| `gemini/gemini-3.1-flash-lite` | Google AI Studio | `GOOGLE_API_KEY` (first choice) |
| `groq/openai/gpt-oss-120b` | Groq | `GROQ_API_KEY` |
| `anthropic/claude-haiku-5-5` | Anthropic | `ANTHROPIC_API_KEY` |
| `ollama/qwen2.5-coder:7b` | Local Ollama | `OLLAMA_API_BASE` |

## Directory structure

```
sqlsense/
  frontend/               React + Vite app
  backend/
    agent/                nodes.py, graph.py, prompts.py, state.py
    api/                  routes, deps, schemas
    db/                   models, migrations, isolation.py
    ingest/               csv_loader.py, pdf_extract.py, pdf_loader.py, describe.py, embedding.py
    safety/               classifier, sandbox, executor, versions, replace
    insights/             profiles and change reports
    audit/                audit log
    core/                 config, LLM fallback chain
    practice/             problems.json
  evals/                  run_eval.py, results/
  tools/                  check_models.py, fetch_model.py, graphify.py
  models/                 embedding model (`make models`, not in git)
  docs/                   api-contract.md, DECISIONS.md, architecture.md, graph.json, graph.mmd
  .antigravity/workflows/ edit-file.md, new-feature.md
  docker-compose.yml      Postgres (pgvector)
  config.yaml             Runtime config (LLM chain, agent, embedding, ingest, safety, sandbox, insights)
  .env.example            Required/optional env vars
```

## Config keys (`config.yaml`)

| Key | Default | Description |
|-----|---------|-------------|
| `llm.model_chain` | see [Models](#models) | litellm model ids, tried in order |
| `llm.max_retries` | `3` | Passes over the chain for transient errors |
| `llm.base_backoff_s` | `1.0` | Backoff between passes (doubles each pass) |
| `llm.request_timeout_s` | `60` | Per-call timeout |
| `agent.top_k_tables` | `5` | Tables returned by understand node |
| `agent.max_repair_attempts` | `3` | Max repair loops |
| `agent.row_limit` | `1000` | LIMIT injected by validate |
| `agent.query_timeout_seconds` | `10` | Postgres statement_timeout |
| `embedding.model` | `sentence-transformers/all-MiniLM-L6-v2` | Model `make models` fetches |
| `embedding.path` | `models/all-MiniLM-L6-v2` | Where the API loads it from (never downloads it) |
| `embedding.warm_on_start` | `true` | Load the model in the background at startup |
| `ingest.max_file_size_mb` | `50` | CSV upload size cap |
| `ingest.max_columns` | `200` | CSV column cap (also each PDF table) |
| `ingest.pdf.max_file_size_mb` | `20` | PDF upload size cap |
| `ingest.pdf.max_pages` | `100` | More pages: HTTP 413 |
| `ingest.pdf.max_tables` | `50` | Later tables are listed as skipped |
| `ingest.pdf.max_cells` | `1000000` | All tables together; more fails the upload |
| `ingest.pdf.max_text_chars` | `2000000` | Text of later pages is skipped |
| `ingest.pdf.timeout_seconds` | `120` | The parsing process is killed after this (also its CPU limit) |
| `ingest.pdf.memory_mb` | `2048` | Address-space limit of the parsing process (Linux only) |
| `ingest.pdf.ocr` | `true` | OCR scanned pages with Tesseract, if installed |
| `ingest.pdf.ocr_max_pages` | `20` | Later scanned pages are skipped |
| `ingest.pdf.ocr_dpi` / `ocr_lang` / `ocr_page_timeout_seconds` | `200` / `eng` / `30` | OCR rendering, language, per-page timeout |
| `ingest.pdf.chunk_chars` / `chunk_overlap` | `1000` / `150` | Size of the text passages |
| `ingest.pdf.max_chunks` | `1000` | Passages kept per PDF |
| `agent.top_k_passages` | `5` | Passages given to a document answer |
| `agent.document_route_margin` | `0.05` | How much nearer (cosine distance) text must be than the nearest table to answer from the document |
| `safety.extra_allowed_functions` | `[]` | Functions user SQL may call beyond the built-in allowlist |
| `sandbox.max_result_bytes` | `20971520` | Stop reading a result after ~20 MB |
| `sandbox.max_cell_chars` | `10000` | Longer text values are cut in responses |
| `sandbox.max_concurrent_per_user` | `2` | More concurrent queries per user get HTTP 429 |

## Environment variables (`.env`)

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABASE_URL` | Yes | API runtime connection; should log in as `sqlsense_app` |
| `MIGRATION_DATABASE_URL` | No | Superuser/owner connection for migrations (default: `DATABASE_URL`) |
| `SQLSENSE_APP_PASSWORD` | No | Password the migration gives `sqlsense_app` (dev default if unset) |
| `SANDBOX_DB_PASSWORD` | No | Password the migration gives both sandbox roles (dev default if unset) |
| `SANDBOX_RO_URL`, `SANDBOX_RW_URL` | No | Override the sandbox connections (default: derived from `DATABASE_URL`) |
| `JWT_SECRET` | Yes | Secret for JWT signing |
| `GOOGLE_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY` | At least one LLM | Provider keys; models without a key are skipped |
| `OLLAMA_API_BASE` | No | Local Ollama URL (enables the Ollama model) |
| `CORS_ORIGINS` | No | Comma-separated allowed origins (default `http://localhost:5173`) |
| `ADMIN_EMAILS` | No | Comma-separated emails that get the admin role on registration |

## API surface

Full contract defined in `docs/api-contract.md`.

| Method | Path | Summary |
|--------|------|---------|
| POST | `/api/auth/register` | Register new user |
| POST | `/api/auth/login` | Login, get JWT |
| GET | `/api/auth/me` | Current user info |
| GET | `/api/datasources` | List user's datasources |
| POST | `/api/datasources/upload` | Upload a CSV or PDF |
| DELETE | `/api/datasources/{id}` | Delete datasource |
| GET | `/api/datasources/{id}/schema` | Get table schemas |
| GET | `/api/datasources/{id}/preview` | Preview table rows |
| POST | `/api/query` | Run NL→SQL query (SSE stream) |
| GET | `/api/query/history` | Query run history |
| GET | `/api/practice/problems` | List practice problems |
| GET | `/api/practice/problems/{id}` | Get problem details |
| POST | `/api/practice/problems/{id}/attempt` | Check user's SQL |
| POST | `/api/datasources/{id}/reupload` | Stage new data for a table; returns a change report + change request |
| GET | `/api/datasources/{id}/versions` | Versions of the datasource's tables |
| POST | `/api/sql/classify` | How a statement would be handled |
| POST | `/api/sql/run` | Run a read-only statement |
| POST | `/api/sql/preview` | Dry-run a write; returns a change request to confirm |
| POST | `/api/sql/changes/{id}/confirm` \| `reject` \| `undo` | Act on a change request |
| GET | `/api/history` | The user's own audit history (`/api/history/{id}/diff` for before/after) |
| GET | `/api/versions/{id}/report` | What changed in a version and which queries it affects |
| GET/POST/PATCH/DELETE | `/api/saved-queries` | Saved read queries |
| GET | `/api/admin/history` | Everyone's history (admins; CSV at `/export.csv`) |

## Eval results

`make eval` (`evals/run_eval.py`) runs the agent on `backend/practice/problems.json` with each
configured model alone (no fallback), on deterministic seed data in a scratch database
(`sqlsense_eval` on the Docker Postgres, dropped and re-created each run). A problem is
correct when the agent's final SQL returns the same rows as the problem's `gold_sql`. Each
run writes `evals/results/<model>-<time>.json` (with every problem's SQL) and prints this table.
It calls the real providers (paid or rate-limited).

| Model | Correct | First try | After repair | Ran | p50 (ms) | p95 (ms) | Avg tokens | Date |
|---|---|---|---|---|---|---|---|---|
| `gemini/gemini-3.1-flash-lite` | 2/2 | 2/2 | 0/2 | 2/2 | 5514 | 11082 | 256 | 2026-12-13 |
| `groq/openai/gpt-oss-120b` | 1/2 | 1/2 | 0/2 | 2/2 | 1315 | 17091 | 644 | 2026-12-13 |

Two problems are too few to compare models; treat this as a smoke test. The `gpt-oss-120b` miss
is `practice_2` ("total amount spent by each customer"): it used a LEFT JOIN, listing customers
with no orders at 0, and grouped by name only. That is a defensible reading, but not the gold result.

## Setup

```bash
cp .env.example .env      # add at least one LLM key and a JWT_SECRET
make dev                  # installs deps and the embedding model, starts Postgres, migrates, runs API (:8000) + web (:5173)
make test                 # test suite (fake LLM, needs `make db`)
```

Requires Python 3.12 (via `uv`), Node 20+, and Docker.

`make models` saves the embedding model to `models/` (about 90 MB, once; `make setup` runs it).
The API only loads it from there. Without it, table lookup falls back to non-vector matching,
the API logs a warning, and `/health` shows `embedding.ok: false` (an optional check: it does not
make the status `degraded`; `?deep=true` also embeds a test sentence).

PDF tables need nothing extra. OCR for scanned pages needs the Tesseract binary
(`brew install tesseract`, `apt install tesseract-ocr`); without it, scanned pages are listed
as skipped and `/health` shows `ocr.ok: false` (optional, like the embedding model).

Frontend checks: `cd frontend && npm run build && npm run lint && npm test` (Vitest).
To run the web app against an API on another port: `API_URL=http://localhost:8010 npm run dev`.

### Using the app

- **Ask / SQL**: ask a question in plain English, or switch the composer to SQL. Reads run
  directly. Writes show a dry-run preview first (rows affected, the affected columns with how
  many rows each changes and the values before → after, a sample of those rows,
  warnings, whether undo is possible) and only run after Confirm; dangerous changes need the
  table name typed. Executed changes can be undone from the cell or from History.
- **Side panel**: Schema, History (your own actions, with before/after diffs), Versions
  (every version of every table; each opens a change report), Saved (saved queries and
  whether they still work).
- **Re-upload**: the refresh icon next to a datasource uploads new data for a table and shows
  what would change (columns, probable renames, data findings, which of your queries break
  and how to fix them) before anything is replaced. For a table from a PDF, upload the new
  PDF: the table at the same position is used, or name another (`p3_1`).
- **PDFs**: ask about the tables as usual, or about the text ("what is the refund policy?");
  text answers cite pages and show the passages they used. Only tables with ruling lines are
  detected; tables laid out with spaces alone are read as text.
