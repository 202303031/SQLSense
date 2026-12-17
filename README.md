# SQLSense

A multi-user web app where a person asks a question in plain English against their own
data (CSV or PDF uploads) and an agent writes, validates, runs, and (if needed) repairs the
SQL, then returns the rows plus the SQL it used. Every statement, from the agent or typed by
hand, runs in a database-enforced sandbox. Every write is previewed, confirmed, undoable and
recorded in an append-only audit log that each user can download as a change log file, and
risky changes require a second person's approval. Edit sessions let a user change a working
copy of a datasource and then commit it or roll it back.

## Highlights

Every number below comes from `config.yaml`, the migrations, the test suite or
`evals/results/`. None is estimated.

- **Agentic NL→SQL pipeline (LangGraph):** understand → generate → validate → execute → answer,
  with up to **3 self-repair loops** that feed the database error back to the model. Progress
  streams to the UI over SSE, and each node records its latency (`timings_ms`) and token usage.
- **Semantic retrieval with local embeddings:** `all-MiniLM-L6-v2` (**384-dim**) vectors in
  **pgvector**, cosine-distance search over table descriptions and PDF passages (top **5**
  each). A margin of **0.05** decides whether a question goes to SQL or to the document text. The model
  (~90 MB) is loaded from disk and needs no API key or runtime download.
- **LLM fallback chain across 4 providers:** Gemini 3.1 Flash Lite → Groq `gpt-oss-120b` →
  Claude Haiku 5.5 → local Ollama `qwen2.5-coder:7b`. Models without a key are skipped, and 429s,
  5xx errors and timeouts move on to the next model, with up to **3** passes and exponential
  backoff (60 s per call).
- **Database-enforced sandbox:** user and LLM SQL never runs on the app's connection. **3**
  least-privilege login roles (the app is not a superuser), a schema plus 2 roles per user,
  an allowlist of **290** functions, and only the user's own tables may be named. Postgres enforces
  a **60 s** statement timeout, **1 GB** temp files, a **5 s** lock wait, **20** connections,
  **64 MB** `work_mem`, results capped at **1,000 rows / 20 MB**, and **2** concurrent queries
  per user (HTTP 429 beyond that).
- **Safe writes:** a 5-class SQL classifier (READ / WRITE / DDL / DANGEROUS / REJECTED, built on
  sqlglot's syntax tree), a dry-run preview showing the affected rows and each changed column's values
  **before → after**, typed confirmation for destructive statements, a post-write identity
  check, and **one-click undo** from snapshots (**20** versions, **30** days, tables up to **2M** rows).
- **Append-only audit log:** Postgres triggers block UPDATE, DELETE and TRUNCATE on the log, and
  row-level security shows each user only their own history. It records every read, NL query,
  upload, preview, confirmation, execution, rejection, undo and approval decision, including
  failures, with the affected columns, duration and model. Admins can filter it and export CSV.
- **Per-user change log files:** every user can download their own change log as readable
  text (`.log`) or CSV, rendered on request from the audit log (not a second copy on disk), with
  the formula-injection guard and up to **100,000** entries. Admins can download anyone's log.
- **Approval workflow:** **4** access levels (viewer < editor < approver < admin), protected
  columns, approval required for DANGEROUS and DDL changes, a **24 h** expiry, no
  self-approval, and a staleness check that refuses to run a change if the data moved after the
  preview. Approvers work from an Approvals page; admins manage roles and protected columns
  from a Users and access page.
- **Edit sessions on working copies:** "Start edit session" copies a datasource's tables to a
  per-user `<schema>_work` schema; questions, reads and changes go to the copies until the user
  commits (a change report, then one versioned, undoable replace per table, with approval if the
  session was risky or touched protected columns) or rolls back. Idle sessions roll back after
  **12 h**.
- **Sandboxed PDF ingestion:** parsing runs in an isolated `python -I` child process with
  **120 s** CPU and **2 GB** memory limits and caps of **20 MB / 100 pages / 50 tables / 1M cells**.
  Ruled tables become SQL tables, the text becomes ~**1,000-char** passages with page citations,
  and scanned pages go through Tesseract OCR.
- **Change intelligence:** re-uploads produce a "what changed" report (schema diff, probable
  renames, null-rate jumps > **5 pp**, lost uniqueness, out-of-range values, a 0–100 data-quality
  score) and re-check up to **20** recent and saved queries against the new data.
- **Execution-based evaluation:** `make eval` scores a model by whether its SQL returns the same
  rows as hand-written gold SQL, and reports accuracy, first-try vs repaired, p50/p95 latency
  and tokens. See [Eval results](#eval-results).
- **Tested:** **254** backend tests (181 test functions in 24 files; pytest against real
  PostgreSQL 16 and 18 with a fake LLM) and **66** frontend tests (Vitest + Testing Library),
  plus **10** Alembic migrations.

## Architecture overview

SQLSense has three layers: a React frontend, a FastAPI backend, and a LangGraph agent
that runs the natural-language-to-SQL pipeline. Each user's data lives in an
isolated Postgres schema enforced at the database level.

```mermaid
graph LR
    UI[React + Vite] -->|REST / SSE| API[FastAPI]
    API --> AG[LangGraph agent]
    AG -->|litellm fallback chain| LLM[(Gemini / Groq / Claude / Ollama)]
    AG -->|pgvector search| PG[(Postgres 16)]
    API -->|classify, preview, confirm| SAFE[safety layer]
    SAFE -->|SET ROLE u_id_ro / _rw| SB[(sandbox roles)]
    SB --> PG
    API -->|append-only| AUD[(audit_log)]
    API -->|python -I child process| PDF[PDF parser + OCR]
```

### Data entry

1. **Upload CSVs:** each upload becomes a table in the user's private Postgres schema.
2. **Upload PDFs:** one datasource per PDF. Each table in it becomes a table
   (`<name>_p<page>_<n>`), and the text outside the tables is stored in passages that
   questions can be answered from, with page citations. Scanned pages are read with OCR
   (Tesseract) when it is installed, as text only. Parsing runs in a separate process with a
   timeout and resource limits (`backend/ingest/pdf_extract.py`).
3. **Practice mode:** pre-seeded schemas (employees/departments, orders/customers, logs,
   scores) with curated questions in `backend/practice/problems.json`, plus a "paste your
   own question" box for external practice sheets.

## Sandboxing & isolation

Isolation is enforced by Postgres itself, so it holds even if the application code has a bug.
A statement passes these layers in order:

| # | Layer | Where | What it stops |
|---|---|---|---|
| 1 | **Classifier** | `backend/safety/classifier.py` | Parses the full sqlglot tree into READ / WRITE / DDL / DANGEROUS / REJECTED; multi-statement and unparseable SQL is rejected |
| 2 | **Function allowlist** | same | Only 290 known-safe functions (+ `safety.extra_allowed_functions`); `reg*` casts and schema-qualified calls outside `pg_catalog` are rejected |
| 3 | **Own tables only** | same | Catalog views (`pg_tables`, `pg_user`, `pg_stat_activity`, …) and other schemas cannot be named |
| 4 | **Policy** | `backend/safety/policy.py` | Decides by statement class and access level: run, preview + confirm, typed confirm, admin-only, or approval |
| 5 | **Sandbox role** | `backend/safety/sandbox.py` | Reads connect as `sqlsense_sandbox_ro`, dry runs as `sqlsense_sandbox_rw`; inside the transaction they `SET ROLE` to the user's `_ro` / `_rw` role. Leaving that role lands in one that can read nothing |
| 6 | **Database limits** | migration `d1e2f3a4b5c6` | 60 s statement timeout, 5 s lock wait, 60 s idle-in-transaction, 1 GB temp files, 20 connections, read-only default for `_ro` |
| 7 | **Streaming caps** | `backend/safety/sandbox.py` | Server-side cursor; stops at the row limit, 20 MB, or 10,000 chars per cell (`truncated_reason` says which) |
| 8 | **Post-write identity check** | `backend/safety/executor.py` | After a confirmed write, verifies the session's role didn't change; otherwise the write is rolled back and a `sqlsense.security` event is logged |

Other guarantees:

- On registration, Postgres schema `u_{user_id}` is created with two NOLOGIN roles:
  `u_{user_id}_ro` (SELECT) and `u_{user_id}_rw` (owns the tables). No role has any privilege
  on another user's schema.
- An edit session (D40) copies a datasource's tables into `u_{user_id}_work`, owned by the
  runtime. The copies belong to the user's `_rw` role and are readable by `_ro`; `_rw` gets
  CREATE there only while the copies are handed over, so session SQL cannot create tables.
- All CSV and PDF uploads create tables inside that schema only. PDF text passages live in the
  app table `document_chunks`, which only the API runtime can read (user SQL cannot name it).
- `set_config()` and temporary tables are revoked from PUBLIC.
- **PDF parsing sandbox (D35):** a `python -I` child process that imports nothing from the app,
  is killed after `ingest.pdf.timeout_seconds` (also its CPU limit), and gets an address-space
  limit (Linux). Encrypted, damaged and non-PDF files are rejected with their own message. PDF
  text reaches the LLM as untrusted data.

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

## Safe execution

| Class | Examples | What happens |
|---|---|---|
| READ | `SELECT`, `WITH … SELECT` | Runs directly on the read-only sandbox |
| WRITE | `INSERT`, `UPDATE`/`DELETE` with `WHERE`, `MERGE` | Dry-run preview → explicit confirmation |
| DDL | `CREATE TABLE`, `CREATE INDEX`, `DROP INDEX`, `ANALYZE`, `SELECT INTO` | Admin-only by default → preview → confirmation |
| DANGEROUS | `DROP TABLE`, `TRUNCATE`, `ALTER TABLE`, `UPDATE`/`DELETE` without `WHERE` | Preview → type the table name; `DROP`/`TRUNCATE`/`ALTER` are admin-only |
| REJECTED | multiple statements, unparseable SQL, `GRANT`, `COPY`, `SET`, disallowed functions | Never runs |

The preview is a real dry run on the read-write sandbox that is always rolled back. It reports
rows affected out of the total, the **affected columns** (with an UPDATE's expression, how many
rows really change and how many values would become NULL), sample rows with each value
**before → after**, warnings, and whether undo is possible. The confirmed write runs in one
transaction as the user's `_rw` role. Any error rolls back both the change and its snapshot, and
every executed change can be undone from its snapshot (`backend/safety/versions.py`).

## Audit log

`audit_log` (migration `b7d2a9c4e611`) is the system's record of everything that happened:

- **What is logged:** every read, NL query, upload, re-upload, preview, confirmation, execution,
  rejection, undo, approval request and approval decision, **including failures**. Each entry has
  the user, session, datasource, statement class, SQL, status, error, affected columns
  (`affected_columns`, migration `f1a2b3c4d5e6`), duration in ms, model used, prompt version,
  snapshot / version references and a JSON plan.
- **Append-only:** `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers raise
  `audit_log is append-only`, whoever asks. Only a superuser disabling the trigger by hand can
  bypass it.
- **Per-user isolation in the database:** history queries run as `sqlsense_history_reader` with
  row-level security on `audit_log`, `change_requests` and `table_versions`, so a user sees only
  their own rows.
- **API:** `GET /api/history` (filter by table, action, class, status, date, datasource),
  `GET /api/history/{id}/diff` (before/after rows), and for admins `GET /api/admin/history` plus
  `/export.csv`. Cells that start with `=`, `+`, `-`, `@`, tab or CR are escaped against CSV
  formula injection.
- **UI:** the History panel (own entries, before/after diffs, undo, log download) and the admin
  history page (all users, filters, paging, CSV export).
- **Application logs:** a security event such as a role change during a write is logged on
  `sqlsense.security`. LLM fallbacks, embedding and ingest problems are logged on their module loggers.

### Change log files (D39)

Each user can download a log of their own changes, built on request from `audit_log`. There is
deliberately no second copy in `logs/` on the server: it could drift from the database, it would
not be protected by RLS, it would break with several API instances, and it would leave users'
SQL in plain files.

| | |
|---|---|
| Endpoints | `GET /api/history/export.log` / `export.csv` (own log, through the same RLS session as `/api/history`); `GET /api/admin/users/{id}/log.log` / `log.csv` (admins) |
| Filters | Same as `/api/history`, plus `kind=changes` (default) or `kind=all` (adds reads and questions) |
| Contents (`changes`) | Uploads, previews, confirmations and executions, rejections, undos, approval steps, and admin actions (`set_role`, `protect_column`, `unprotect_column`) |
| `.log` format | Oldest first, UTC; one line per entry (time, ACTION, status, class, `table=`, `rows=`, `approver=`), then indented `columns:`, `request:`, `sql:`, `note:`, `error:` lines |
| `.csv` columns | `time_utc, action, status, statement_class, table, columns, rows, user, approver, note, question, sql, error, change_request_id, datasource_id` |
| Limits | Up to 100,000 entries; formula-injection guard on every cell |
| UI | Download buttons in the History panel and on the Users and access page |

Example `.log` lines (illustrative):

```
2026-12-17T10:42:03Z  PREVIEW           previewed    WRITE  table=employees  rows=4
    columns: salary: update 4 rows
    sql: UPDATE employees SET salary = salary * 1.1 WHERE department_id = 3
2026-12-17T10:43:10Z  EXECUTE           executed     WRITE  table=employees  rows=4
```

## Approval workflow (D38)

Code: `backend/safety/policy.py`, `backend/safety/executor.py`, migration `a2b3c4d5e6f7`;
UI: `frontend/src/screens/Approvals.tsx`, `frontend/src/screens/AdminUsers.tsx`.

**Access levels:** `viewer` < `editor` < `approver` < `admin`. New accounts are editors
(existing `user` rows become `editor`), and emails in `ADMIN_EMAILS` become admins.

| Level | Can |
|---|---|
| viewer | Read only; every write is refused |
| editor | Preview and confirm writes; changes that need approval wait for an approver |
| approver | Everything an editor can, plus approve or reject other people's pending changes |
| admin | Everything, including DDL, `DROP`, `TRUNCATE` and `ALTER`; their own changes never wait |

**When a change waits for approval** (`backend/safety/policy.py::approval_reasons`):

- its class is in `approval.required_for` (`DANGEROUS` and `DDL` by default), or
- it touches a **protected column** (`protected_columns`, set by an admin per table/column).

```mermaid
stateDiagram-v2
    [*] --> previewed: preview (dry run)
    previewed --> executed: confirm (no approval needed)
    previewed --> pending_approval: confirm (approval required)
    pending_approval --> executed: approver approves, data unchanged
    pending_approval --> stale: approver approves, data changed since preview
    pending_approval --> rejected: approver rejects (note required)
    pending_approval --> expired: not decided within approval.ttl_hours (24 h)
    pending_approval --> withdrawn: requester withdraws
```

Rules:

- **No self-approval:** an approver cannot decide on their own request.
- **Runs as the requester:** an approved change is re-classified and re-checked against the
  requester's current access level, then runs with the requester's role, not the approver's.
- **Staleness check:** before running, the change is dry-run again. If the affected row count or
  the target tables' row counts differ from the preview, it is not run. It becomes `stale`, and
  the requester must preview it again.
- **Approvers see only the preview:** they decide from the stored preview (affected columns and
  counts, up to 10 sample rows, warnings) and get no access to the requester's schema.
- **Both sides are audited:** the decision is written to the approver's and the requester's
  history, with reasons and note.

**Screens:** `/approvals` (approvers and admins) lists pending requests with a badge count,
showing the preview, reasons and requester, with Approve or Reject (a note is required). Requesters
see their waiting changes and can withdraw them. `/admin/users` (admins) sets each user's level,
protects or unprotects columns of their tables, and downloads their change log.

## Edit sessions (D40)

Code: `backend/safety/worksession.py`, `backend/api/work_sessions.py`, migration `b3c4d5e6f7a8`;
UI: `frontend/src/components/workspace/EditSession.tsx`.

An edit session lets you make several changes to a datasource and then decide whether to keep
them. The originals are untouched until you commit.

- **Start:** "Start edit session" (above the notebook) copies every table of the datasource
  into the work schema `<schema>_work`, under the same names. Datasources whose tables have more
  than `safety.snapshot_max_rows` rows together cannot start one. A bar shows the number of
  changes, the columns touched, and when the session will roll back if left unused.
- **Changes go to the copy:** while the session is open, every question, SQL read, preview and
  confirmed change on that datasource uses the copies (the request runs with
  `search_path = <schema>_work, <schema>`). Writes are still previewed and confirmed, but they
  are neither versioned nor sent for approval, since only the copy changes. SQL run without a
  datasource still reaches the originals.
- **Commit:** "Commit…" compares each changed copy with its original and shows the change report
  of a re-upload (rows, columns, probable renames, queries that break). Confirming replaces the
  original as one new version per table, which can be undone. A commit needs an approver if the
  session ran DANGEROUS or DDL statements, touched a protected column, or the change is
  breaking. It is refused if the original changed outside the session; a rejected or expired
  commit reopens the session instead of losing the work.
- **Roll back:** drops the copies; nothing else changes.
- **Idle sessions:** a session unused for `work_session.idle_hours` (**12**) is rolled back the
  next time its datasource is used.
- **Re-upload is blocked** while a session is open (HTTP 409), and deleting the datasource drops
  the copies. Signing out with an open session asks whether to keep it or roll it back.
- **Audit:** `session_start`, `session_commit` and `session_rollback` are logged (in the change
  log file with `kind=all`). Each statement in a session records the session in its plan, and its
  preview and execution appear in the change log like any other change.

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

- Agent nodes delegate LLM calls to a litellm wrapper (`backend/core/llm.py`) that walks the
  prioritized `model_chain`.
- If the primary provider (e.g. Gemini) returns a 429, a 5xx or a timeout, the wrapper falls
  back to the next provider (Groq, Anthropic, Ollama). Retired models are skipped instead of
  retried.

### Agent nodes

| Node | Purpose | Calls LLM? | Writes DB? |
|------|---------|-----------|-----------|
| understand | Embed question, similarity-search tables and PDF passages in pgvector, return top-k and the route (SQL or document) | No | No |
| generate | Prompt with retrieved DDL + few-shot examples, return SQL | Yes | No |
| validate | Classify with the safety classifier (reject DDL/DML), check table refs, inject LIMIT, EXPLAIN dry run on the sandbox | No | No |
| execute | Run SQL on the read-only sandbox role | No | Read only |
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

## Embeddings & retrieval

| | |
|---|---|
| Model | `sentence-transformers/all-MiniLM-L6-v2` (~90 MB, saved to `models/` by `make models`) |
| Dimensions | **384** (`Vector(384)` columns in `table_embeddings` and `document_chunks`) |
| Store / search | pgvector, cosine distance |
| What is embedded | A generated description of each table (columns, types, sample values) and each PDF text passage (~1,000 chars, 150 overlap, up to 1,000 per PDF) |
| Retrieval | Top **5** tables (`agent.top_k_tables`) and top **5** passages (`agent.top_k_passages`) |
| Routing | Answer from the document when its nearest passage is closer than the nearest table by > **0.05** |
| Fallback | Without the model: non-vector table matching, and full-text search for text-only PDFs; `/health` reports `embedding.ok: false` |

## Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React 19 + TypeScript + Vite, TanStack Query, React Router, Zustand, Tailwind, Vitest |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 + psycopg3, Alembic, Pydantic v2 |
| Agent | LangGraph, litellm (model wrapper), sqlglot (SQL parsing) |
| Storage | Postgres 16 (Docker), pgvector for schema and passage embeddings |
| PDFs | pdfplumber (tables, text), pytesseract + Tesseract for scanned pages (optional) |
| Embeddings | sentence-transformers `all-MiniLM-L6-v2` (384-dim), saved once to `models/` by `make models` (local, no API key, no download at runtime) |
| Observability | Append-only audit log (`/api/history`), per-node `timings_ms` and `tokens`, `/health` (DB + migration revision, LLM keys, runtime role / superuser, sandbox connectivity, embedding, OCR; `?deep=true` makes live calls), LLM fallback and `sqlsense.security` logs |

## Models

`llm.model_chain` in `config.yaml` is tried in order. A model whose provider key is not set is
skipped, and transient errors (429, 5xx, timeouts) move on to the next one. Check the names
against the live providers with `make check-models`.

| Model | Provider | Key |
|-------|----------|-----|
| `gemini/gemini-3.1-flash-lite` | Google AI Studio | `GOOGLE_API_KEY` (first choice) |
| `groq/openai/gpt-oss-120b` | Groq | `GROQ_API_KEY` |
| `anthropic/claude-haiku-5-5` | Anthropic | `ANTHROPIC_API_KEY` |
| `ollama/qwen2.5-coder:7b` | Local Ollama | `OLLAMA_API_BASE` |

## Eval results

`make eval` (`evals/run_eval.py`) runs the agent on `backend/practice/problems.json` with each
configured model alone (no fallback), on deterministic seed data in a scratch database
(`sqlsense_eval` on the Docker Postgres, dropped and re-created each run).

**Accuracy is execution accuracy:** a problem counts as correct only when the agent's final
SQL returns the same rows as the problem's hand-written `gold_sql`. A query that merely runs does
not count. Each run writes `evals/results/<model>-<time>.json` (with every problem's SQL) and
prints this table. It calls the real providers, which are paid or rate-limited.

| Model | Correct | First try | After repair | Ran | p50 (ms) | p95 (ms) | Avg tokens | Date |
|---|---|---|---|---|---|---|---|---|
| `gemini/gemini-3.1-flash-lite` | 2/2 (100%) | 2/2 | 0/2 | 2/2 | 5514 | 11082 | 256 | 2026-12-13 |
| `groq/openai/gpt-oss-120b` | 1/2 (50%) | 1/2 | 0/2 | 2/2 | 1315 | 17091 | 644 | 2026-12-13 |

Two problems are too few to compare models; treat this as a smoke test. To get meaningful
numbers, add problems (with `gold_sql` and a schema) to `backend/practice/problems.json` and
re-run `make eval`. The `gpt-oss-120b` miss is `practice_2` ("total amount spent by each customer"):
it used a LEFT JOIN, listing customers with no orders at 0, and grouped by name only. That is a
defensible reading, but not the gold result.

## Tests

| Suite | Count | Command |
|---|---|---|
| Backend (pytest, real Postgres, fake LLM) | 254 tests (181 test functions in 24 files) | `make test` |
| Backend, live providers | marked `live` | `make test-live` |
| Frontend (Vitest + Testing Library) | 66 tests | `cd frontend && npm test` |

Backend suites cover the classifier, the sandbox (role escapes, catalog access, limits), safe
execution and undo, column impact, approvals (roles, self-approval, staleness, expiry), the audit
log (append-only, RLS) and change log files, edit sessions (copies, commit, rollback, idle
expiry), isolation between users,
migrations, CSV/PDF ingestion and re-upload, the agent routes, the eval harness, and an
end-to-end smoke test (upload → ask → correct answer).

## Directory structure

```
sqlsense/
  frontend/               React + Vite app
  backend/
    agent/                nodes.py, graph.py, prompts.py, state.py
    api/                  routes, deps, schemas
    db/                   models, migrations, isolation.py
    ingest/               csv_loader.py, pdf_extract.py, pdf_loader.py, describe.py, embedding.py
    safety/               classifier, policy, sandbox, executor, impact, versions, replace, worksession
    insights/             profiles and change reports
    audit/                audit log (log.py), before/after diffs (diff.py), change log files (export.py)
    core/                 config, LLM fallback chain
    practice/             problems.json
  evals/                  run_eval.py, results/
  tests/                  pytest suites (safety, audit, db, insights, agent, smoke, ingest)
  tools/                  check_models.py, fetch_model.py, graphify.py, llm_resilience_check.py
  models/                 embedding model (`make models`, not in git)
  docs/                   api-contract.md, DECISIONS.md, architecture.md, graph.json, graph.mmd
  .antigravity/workflows/ edit-file.md, new-feature.md
  docker-compose.yml      Postgres (pgvector)
  config.yaml             Runtime config (LLM chain, agent, embedding, ingest, approval, work_session, safety, sandbox, insights)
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
| `agent.top_k_passages` | `5` | Passages given to a document answer |
| `agent.document_route_margin` | `0.05` | How much nearer (cosine distance) text must be than the nearest table to answer from the document |
| `agent.max_repair_attempts` | `3` | Max repair loops |
| `agent.row_limit` | `1000` | LIMIT injected by validate |
| `agent.query_timeout_seconds` | `10` | Postgres statement_timeout for agent queries |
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
| `approval.enabled` | `true` | Turn the approval workflow on or off (D38) |
| `approval.required_for` | `[DANGEROUS, DDL]` | Statement classes that wait for an approver (admins never wait) |
| `approval.ttl_hours` | `24` | A pending request not decided by then expires |
| `work_session.idle_hours` | `12` | An edit session unused this long is rolled back (D40) |
| `safety.users_can_run_ddl` | `false` | Let non-admins run DDL |
| `safety.write_timeout_seconds` | `60` | Timeout for confirmed writes |
| `safety.work_mem` | `64MB` | Per-operation memory cap for user queries |
| `safety.snapshot_max_rows` | `2000000` | Larger tables can be changed, but without undo |
| `safety.snapshot_keep_versions` | `20` | Undo snapshots kept per table |
| `safety.snapshot_max_age_days` | `30` | Older snapshots are dropped |
| `safety.extra_allowed_functions` | `[]` | Functions user SQL may call beyond the built-in allowlist |
| `sandbox.max_result_bytes` | `20971520` | Stop reading a result after ~20 MB |
| `sandbox.max_cell_chars` | `10000` | Longer text values are cut in responses |
| `sandbox.max_concurrent_per_user` | `2` | More concurrent queries per user get HTTP 429 |
| `sandbox.pool_size` / `max_overflow` | `5` / `5` | Connection pool per sandbox role, per API process |
| `insights.null_rate_jump` | `0.05` | Flag a column whose share of missing values rises by more than this |
| `insights.recent_queries` | `20` | Recent reads re-checked after a change |
| `insights.compare_timeout_seconds` | `5` | Per query, when comparing results before vs after |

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
| GET | `/api/history/export.log` \| `export.csv` | The user's own change log file |
| GET | `/api/approvals` | Pending requests (`scope=pending`, approvers) or your own (`scope=mine`); `/count` for the badge |
| GET | `/api/approvals/{id}` | One approval request with its preview |
| POST | `/api/approvals/{id}/approve` \| `reject` | Decide on someone else's request (reject needs a note) |
| POST | `/api/work-sessions` | Start an edit session: copy a datasource's tables (`{datasource_id}`) |
| GET | `/api/work-sessions/current` | The datasource's open edit session (`?datasource_id=`), or `null` |
| POST | `/api/work-sessions/{id}/commit` | Change requests (with change reports) that replace the originals with the copies |
| POST | `/api/work-sessions/{id}/rollback` | Drop the copies |
| GET/PATCH | `/api/admin/users` (`/{id}`) | List users, set a user's access level (admins) |
| GET | `/api/admin/users/{id}/tables` | A user's tables and columns with protection status (admins) |
| GET | `/api/admin/users/{id}/log.log` \| `log.csv` | A user's change log file (admins) |
| GET | `/api/versions/{id}/report` | What changed in a version and which queries it affects |
| GET/POST/PATCH/DELETE | `/api/saved-queries` | Saved read queries |
| GET | `/api/admin/history` | Everyone's history (admins; CSV at `/export.csv`) |

## Setup

```bash
cp .env.example .env      # add at least one LLM key and a JWT_SECRET
make dev                  # installs deps and the embedding model, starts Postgres, migrates, runs API (:8000) + web (:5173)
make test                 # test suite (fake LLM, needs `make db`)
```

Requires Python 3.12 (via `uv`), Node 20+, and Docker.

`make models` saves the embedding model to `models/` (about 90 MB, once; `make setup` runs it).
The API only loads it from there. Without it, table lookup falls back to non-vector matching,
the API logs a warning, and `/health` shows `embedding.ok: false`. This is an optional check and
does not make the status `degraded`; `?deep=true` also embeds a test sentence.

PDF tables need nothing extra. OCR for scanned pages needs the Tesseract binary
(`brew install tesseract`, `apt install tesseract-ocr`); without it, scanned pages are listed
as skipped and `/health` shows `ocr.ok: false` (optional, like the embedding model).

Frontend checks: `cd frontend && npm run build && npm run lint && npm test` (Vitest).
To run the web app against an API on another port: `API_URL=http://localhost:8010 npm run dev`.

### Using the app

- **Ask / SQL:** ask a question in plain English, or switch the composer to SQL. Reads run
  directly. Writes show a dry-run preview first (rows affected, the affected columns with how
  many rows each changes and the values before → after, a sample of those rows,
  warnings, whether undo is possible) and only run after Confirm. Dangerous changes need the
  table name typed. Executed changes can be undone from the cell or from History.
- **Side panel:** Schema, History (your own actions, with before/after diffs), Versions
  (every version of every table; each opens a change report), Saved (saved queries and
  whether they still work).
- **Re-upload:** the refresh icon next to a datasource uploads new data for a table and shows
  what would change (columns, probable renames, data findings, which of your queries break
  and how to fix them) before anything is replaced. For a table from a PDF, upload the new
  PDF: the table at the same position is used, or name another (`p3_1`).
- **PDFs:** ask about the tables as usual, or about the text ("what is the refund policy?").
  Text answers cite pages and show the passages they used. Only tables with ruling lines are
  detected; tables laid out with spaces alone are read as text.
- **Change log:** download your own log of changes as text or CSV from the History panel.
- **Approvals:** a change that needs approval shows "waiting for approval" after Confirm. An
  approver decides on the Approvals page, and you can withdraw it until then.
- **Edit sessions:** "Start edit session" to work on a copy of the datasource. Change as much
  as you like, then Commit (review the change report and confirm each table; risky sessions
  need an approver, and the commit can be undone) or Roll back. Re-upload is unavailable
  until the session ends, and an unused session rolls back after 12 hours.
- **Admin:** a history page with every user's audit entries, filters and CSV export, and a Users
  and access page for levels, protected columns and each user's change log.
