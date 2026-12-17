# Changelog

## [Unreleased] — v2 upgrade (`upgrade/sqlsense-v2`)

### Added (Phase 11: edit sessions)
- **Edit sessions:** "Start edit session" copies a datasource's tables. Until the session ends, every question, SQL read, preview and confirmed change on that datasource works on the copies; the originals are untouched. A bar above the notebook shows the number of changes and the columns touched (D40).
- **Commit** compares each changed copy with its original (the change report of a re-upload) and replaces it after confirmation, as one versioned, undoable change per table. It needs an approver when the session ran DANGEROUS or DDL statements or touched protected columns. A rejected or expired commit reopens the session.
- **Roll back** throws the copies away. Idle sessions roll back by themselves after `work_session.idle_hours` (12). Signing out with an open session asks whether to keep it or roll it back, and the browser warns before leaving the page.
- `/api/work-sessions`; migration `b3c4d5e6f7a8`; `work_session` section in `config.yaml`.

### Documentation (Phase 11)
- README: edit sessions (how they work, endpoints, `work_session.idle_hours`), current test counts. The backend suite (254 tests) passes on PostgreSQL 16 and 18.

### Fixed (Phase 11)
- A write whose dry run reached every row was reclassified as DANGEROUS after its approval had already been decided, so it did not wait for an approver.

### Added (Phase 10: change log files)
- Every user can download their **change log** from the History tab, as text (`.log`) or CSV, and admins can download any user's from Users and access. Each entry has the UTC time, action, status, table, affected columns, rows, approver and note, and the SQL. Entries are oldest first, changes only by default (`kind=all` adds reads and questions) (D39).
- `GET /api/history/export.{log,csv}`, `GET /api/admin/users/{id}/log.{log,csv}`.
- History shows approval steps and admin actions with their own labels and statuses (pending, approved, stale).

### Added (Phase 9: access levels and approvals)
- Roles **viewer < editor < approver < admin**. Viewers only read; existing users and new accounts are editors (D38).
- **Approvals.** DANGEROUS and DDL changes, and changes to columns an admin **protected**, wait after the requester confirms. An approver or admin who is not the requester approves (the change then runs as the requester, only if a fresh dry run still affects the same rows) or rejects with a note. Requests expire after `approval.ttl_hours` (24) and can be withdrawn. Admins' own changes never wait. Re-uploads of tables with protected columns wait too.
- Approvals page (approvers and admins) with a badge of waiting requests, showing each request's affected columns and sample; SQL cells and re-uploads show "Waiting for an approver" and follow the decision.
- Users and access page (admins): set roles, protect or unprotect columns of any user's tables. Protected columns have a lock in the Schema tab.
- `/api/approvals`, `/api/admin/users`, `/api/admin/protected-columns`; migration `a2b3c4d5e6f7`; `approval` section in `config.yaml`.

### Changed (Phase 9)
- `users.role` values: `user` became `editor`.

### Added (Phase 8: column impact)
- Write previews list the **affected columns**: which columns an UPDATE sets (with its expression), an INSERT fills, an ALTER adds, drops, renames or retypes; every column for DELETE, TRUNCATE and DROP TABLE. For an UPDATE without FROM, each column also gets the number of rows whose value really changes and how many values would become NULL, and the sample rows show each changed value **before → after** (D37).
- `PreviewResponse.columns` and `sample_after`; the same in a change request's `preview`.
- The audit log records each write's affected columns (`audit_log.affected_columns`, migration `f1a2b3c4d5e6`), at preview, confirmation and execution. The History panel shows them.

### Added (Phase 7: PDF ingestion)
- PDF uploads (`POST /api/datasources/upload` with a `.pdf`, up to 20 MB and 100 pages): one datasource per PDF, a table per detected (ruled) table named `<name>_p<page>_<n>`, with a table continued on the next page under the same header merged into one, and the text outside the tables stored as passages for questions. Thousands separators in table cells are read as numbers. The response's `report` lists the tables, the pages that gave text, OCR'd pages and what was skipped and why (D33, D34, defect #4).
- Document answers: questions nearer a PDF's text than its tables are answered from the passages by a new `answer_document` agent step. The answer cites pages, and the stream's `answer` gains `kind` (`sql` | `document`) and `sources` (`{page, text, ocr}`). Without an LLM the passages are the answer; without embeddings, text-only PDFs use full-text search (D33).
- OCR of scanned pages with Tesseract when installed (text only, up to 20 pages per PDF). `/health` reports `ocr` as an optional check (D36).
- Re-upload of a table from a PDF: the table at the same position in the new PDF, or the one named in `source_table` (`p3_1`); 400 with the tables found otherwise (D34).
- `table_versions.source` (the file, and for PDFs the table key and pages, of each upload and re-upload; an undo keeps the restored version's) in `GET /api/datasources/{id}/versions`; `source_kind` (`csv` | `pdf`) on datasources. Migration `e5f6a7b8c9d0` also adds `document_chunks`.
- Frontend: the upload dialog takes PDFs and shows a summary of what was read; re-upload takes a PDF and a table position; document answers show their sources with page numbers and an OCR mark; PDF datasources have an icon; datasources without tables have no re-upload button.
- Settings `ingest.pdf.*`, `agent.top_k_passages`, `agent.document_route_margin`. Dependency `pytesseract==0.3.13`.

### Security (Phase 7)
- PDFs are parsed in a separate `python -I` process that imports nothing from the app, is killed after `ingest.pdf.timeout_seconds` and gets CPU and (Linux) memory limits, with page, table, cell and text caps. PDFs that need a password, damaged files and non-PDFs are rejected with their own message (D35).
- PDF text is given to the LLM as untrusted data, like table samples. Passages are stored in an app table only the runtime role can read.

### Changed (Phase 7)
- Upload errors: 415 for files that are neither `.csv` nor `.pdf`, 413 for PDFs over the page, time or memory limits.
- Table descriptions of PDF tables mention the pages and file they came from.

### Changed (Phase 6)
- `GET /api/admin/history/export.csv` accepts `email`, like the list it exports.
- `POST /api/auth/register` requires a password of at least 8 characters and an email address with an `@` (422 otherwise).
- The agent graph no longer uses a checkpointer. `MemorySaver` kept every run's state in memory and nothing read it back; `/api/query` now reads the final state from the run's output (D31, defect #11).
- The embedding model is saved once to `models/` by `make models` (`make setup` runs it) and the API loads it from there with `local_files_only`; it never downloads it at runtime. It is loaded in the background at startup (`embedding.warm_on_start`). New settings `embedding.path` and `embedding.warm_on_start`; `embedding.model` is now the full HuggingFace id (D32, defect #10).

### Added (Phase 6)
- Admin history page (`/admin/history`, linked from the left rail for admins only). It shows every user's entries, filters by user email, action, statement class, status and dates, pages through them, expands an entry to its question, SQL and details, and exports the filtered rows as CSV. Other users are redirected to the workspace.
- The upload dialog's "Detected columns" box (hard-coded until now) shows the file's own header: the column names the table will get and the types the upload will probably give them. It reads up to 256 KB / 200 rows in the browser, mirroring the server's name cleaning and pandas' type inference, and warns above 200 columns.
- Sign-in and registration screen, replacing the fixed test user the app signed in as automatically. Registering asks for the password twice. A 401 from the API (an expired token) signs out. Signing out clears cached data and notebook cells, so the next user sees nothing of the previous one.
- Eval harness rewritten (`evals/run_eval.py`, `make eval`): seeds deterministic data and scores each problem by comparing the agent's result with `gold_sql` (it used to count any query that ran as correct, on empty tables). Each model runs alone, without the fallback chain; default models are the configured chain's models with a key. It runs in its own scratch database (`--db`, must be named `sqlsense_eval*`; it is dropped and re-created) and writes only to `evals/results/`, then prints a table. Results for `gemini/gemini-3.1-flash-lite` and `groq/openai/gpt-oss-120b` are in the README.
- `/health` reports `embedding` (`ok`, `model`, `path`, `loaded`; with `?deep=true` also `dim` from a test sentence). It is optional (`required: false`) and does not make the status `degraded`.

### Fixed (Phase 6)
- CSV export: a question or SQL starting with `=`, `+`, `-` or `@` ran as a formula when the file was opened in a spreadsheet; such cells now get a leading `'`.
- README: the models table listed retired models (now the configured chain), the stack said Python 3.11 (it is 3.12), Langfuse was still listed (removed in Phase 1) in the stack, directory tree and env vars, the config table documented `model.*` keys that no longer exist (now `llm.*`), and the agent state table listed `user_id` and `cost_usd` and missed five fields. The unused `cost_usd` field is removed from `AgentState`.
- `evals/run_eval.py` failed on import (`route_after_repair` no longer exists), defaulted to a retired model, kept resume state in `evals/eval_state.json` and appended rows to README.md.
- Registrations at the same time could fail with HTTP 500 "tuple concurrently updated": each one granted USAGE on the shared `sqlsense_snapshots` schema. Provisioning now takes a transaction-scoped advisory lock before that grant.
- Uploading a CSV whose table name had belonged to a deleted datasource returned HTTP 500 (`uq_table_versions_user_table_version`): uploads always wrote version 1, but deleting a datasource keeps its version rows. Uploads now continue the table's version chain, deleting a datasource records a dropped `delete` version for each table, and the change report of a version that follows a dropped one describes a new table instead of comparing with the dropped one.

### Added (Phase 5: frontend)
- `docs/api-contract.md` covers every endpoint (direct SQL, history, versions, reports, saved queries, re-upload) and the exact stream format; `frontend/src/api/types.ts` mirrors it (D29).
- API client keeps HTTP status on errors (`ApiError`), explains 410/429, and sends `X-Session-Id` per browser tab.
- SQL cells: the composer has Ask / SQL modes. Reads run directly; writes show a dry-run preview (rows affected of total, sample of rows before, warnings, whether undo is possible, expiry countdown), then Confirm or Reject; dangerous changes need the table name typed; executed changes can be undone from the cell (D30).
- "Edit as SQL" and "Save query" on answered questions; "Save query" on SQL reads.
- Side panel with tabs: Schema, History, Versions, Saved.
  - History: the user's own audit entries for the datasource, filterable by action and status, paged; an entry expands to its SQL, details and before/after diff, and offers Undo where the server allows it.
  - Versions: every version of every table (action, rows, quality score); a version opens its change report.
  - Saved: saved queries with their last re-check status (ok / changed / broken) and error; run, rename, edit SQL, delete.
- Change reports: summary, rows and quality before → after, column changes including probable renames, data findings, the user's affected queries with suggested fixes ("Apply fix" updates a saved query), and recommendations that open as SQL cells.
- Re-upload: a refresh icon next to each datasource uploads new data for a table (with a table picker when there are several), shows the change report, and replaces the table only after confirmation (typing the table name when required); the replacement can be undone.
- Upload errors are shown instead of being swallowed.
- `API_URL` sets the dev server's API proxy target (default `http://localhost:8000`).
- Frontend tests with Vitest (`npm test`): SSE parsing, stream handling, client errors.

### Fixed (Phase 5)
- NL answers never appeared: the UI waited for `status: "done"`, the server sends `"completed"`. Errors now show the server's message, and a cut-off stream is reported instead of spinning forever.
- The agent trace read the payload of "running" events, which have none.
- Results show when they were truncated (row limit, size limit, long values) and which model answered; the removed `cost_usd` is no longer shown.
- Stop now cancels the HTTP request instead of only ignoring further events.

### Removed (Phase 5)
- `frontend/src/api/mock.ts` (unused, and it encoded the wrong stream format).

### Security (sandbox SQL execution)
- Migration `d1e2f3a4b5c6` (PostgreSQL 16+, run as a superuser) creates login roles `sqlsense_app` (API runtime, not a superuser), `sqlsense_sandbox_ro` and `sqlsense_sandbox_rw`, with grants, RLS policies and database-enforced limits (D23, D24).
- Every read of user or LLM SQL now runs on the read-only sandbox role: `/api/sql/run`, the agent's validate and execute steps, datasource preview, change-report comparisons and preview samples. Preview dry runs run on the read-write sandbox role and are always rolled back.
- `set_config()` is revoked from PUBLIC and temporary tables from PUBLIC in the app database.
- Functions in user SQL are checked against an allowlist instead of a blocklist (`safety.extra_allowed_functions` extends it); casts to `reg*` types and schema-qualified calls outside `pg_catalog` are rejected (D25).
- Statements may only name the user's own tables: catalog views such as `pg_tables`, `pg_user`, `pg_stat_activity` are rejected (D25).
- Results are streamed through a server-side cursor and capped by rows and bytes; long text cells are cut. Responses include `truncated_reason` (D26).
- At most 2 concurrent sandbox queries per user (`sandbox.max_concurrent_per_user`); more get HTTP 429.
- Confirmed writes check after the statement that the session's identity did not change, otherwise the change is rolled back and a security event is logged (D27).
- `/health` reports `runtime_role`, `runtime_superuser` and sandbox connectivity; the API logs a warning at startup if it runs as a superuser.

### Changed (sandbox SQL execution)
- The downgrade of migration `b7d2a9c4e611` no longer drops the cluster-wide role `sqlsense_history_reader`; it revokes its grants and policies and keeps the role (D28).
- New settings: `MIGRATION_DATABASE_URL` (Alembic), `SQLSENSE_APP_PASSWORD`, `SANDBOX_DB_PASSWORD`, optional `SANDBOX_RO_URL` / `SANDBOX_RW_URL`; new `sandbox` section in `config.yaml`. `.env.example` now runs the API as `sqlsense_app`.
- **Upgrading an existing install:** set `MIGRATION_DATABASE_URL` to the current (owner) URL, run `make migrate`, then point `DATABASE_URL` at `sqlsense_app` (password `SQLSENSE_APP_PASSWORD`, or the development default). Until then the app keeps working as before but warns that it runs as a superuser.
- Snapshots and staged re-uploads are owned by `sqlsense_app` and readable by their owner's read-only role (replaces the per-transaction grant of D20). User schemas are owned by `sqlsense_app`.
- `backend.db.isolation.user_session` / `get_isolated_session` were removed; use `backend.safety.sandbox`.
- Reading with a rejected statement now returns the rejection reason (e.g. "Function(s) not allowed: set_config") instead of a generic message.
- Tests run the app as `sqlsense_app` and the sandbox roles; `TEST_DATABASE_URL` must be a superuser URL. `evals/run_eval.py` provisions eval schemas with `provision_sql`.

### Added (Phase 4: change intelligence)
- Every table version stores a profile (null rates, distinct counts, uniqueness, min/max/mean, duplicate rows) and a 0–100 data quality score (migration `c4e8f1a2b3d5`).
- `POST /api/datasources/{id}/reupload`: stages a new CSV and returns a "what changed" report plus a `replace_table` change request; confirm/reject/undo through `/api/sql/changes/{id}/…`.
- Change reports: schema diff (added, removed, retyped, probably renamed), data findings (row count, null-rate jumps > 5 pp, lost uniqueness, new duplicate rows, values outside the old range), a plain-language summary and recommendations with actions.
- Saved and recent queries are re-checked after a change: still runs (EXPLAIN), same results (count + checksum, before vs after), with a deterministic fix for renamed columns.
- `GET /api/versions/{id}/report`; saved queries CRUD at `/api/saved-queries`.
- `insights` section in `config.yaml` (thresholds, number of recent queries, comparison timeout).

### Changed (Phase 4)
- Per-user read-only roles get USAGE on `sqlsense_snapshots` (lookup only; no table there is readable without a per-transaction grant).
- `GET /api/datasources/{id}/versions` includes `quality_score`.

### Added (Phase 3: audit log)
- `audit_log` table (migration `b7d2a9c4e611`): append-only via triggers, per-user row-level security.
- Every read, NL query, upload, preview, confirmation, execution, rejection and undo is logged, including failures.
- `GET /api/history` (own entries; filter by table, type, class, status, date, datasource), `GET /api/history/{id}/diff`.
- `GET /api/admin/history` and `GET /api/admin/history/export.csv` (admin only).
- UI for history lands with the frontend pass (see below).

### Added (Phase 2: safe execution)
- SQL classifier (`backend/safety/classifier.py`): READ / WRITE / DDL / DANGEROUS / REJECTED, using sqlglot's full tree.
- `POST /api/sql/run` (reads), `/api/sql/preview` → `/api/sql/changes/{id}/confirm|reject|undo`.
- Dry-run previews with affected-row counts and a sample of affected rows; typed confirmation for destructive statements.
- Writes run in one transaction as a per-user read-write role; any error rolls back the change *and* its snapshot.
- Versioned tables (`table_versions`): uploads are v1, each change adds a version; `GET /api/datasources/{id}/versions`.
- One-click undo from snapshots (retention: 20 per table, 30 days, tables ≤ 2M rows).
- `users.role` (`user`/`admin`), admins via `ADMIN_EMAILS`.
- The agent's validate step uses the same classifier.

### Changed (Phase 2)
- Migration `a1c3e5f7b902` creates a `u_<id>_rw` role for each existing user and transfers their tables to it.
- User tables are owned by the per-user read-write role instead of `app_owner`.

### Fixed (Phase 1: revive)
- App failed to import on a fresh install: SQLAlchemy 2.1 needs `greenlet` explicitly. All deps now pinned (`backend/requirements.txt` lock, Python 3.12).
- Register/login crashed: passlib is incompatible with bcrypt ≥ 4.1; now uses bcrypt directly.
- Groq model `qwen/qwen3.6-27b` was retired; chain now uses `openai/gpt-oss-120b`, and dead models are skipped instead of retried.
- CSV upload was a stub: files are now loaded into the user's schema, described and embedded. Schema and preview endpoints are implemented.
- CSV loader kept only the last 10k-row chunk of large files.
- Repair loop discarded the repaired SQL (`repair -> generate`); now `repair -> validate`. Failure stage is reported correctly.
- `GET /api/auth/me` was missing; bad tokens raised `NameError` instead of 401.
- Frontend/backend contract: history (`?datasource_id=`), practice paths and attempt body now match the client.
- Deleting a datasource now drops its tables.
- docker-compose referenced a missing `init.sql` and a Langfuse image that no longer runs standalone.

### Changed (breaking)
- `GET /api/query/history/{datasource_id}` → `GET /api/query/history?datasource_id=` (what the frontend already called).
- `GET /api/practice` → `GET /api/practice/problems`; attempt takes a JSON body `{"sql": ...}`.
- docker-compose Postgres moved to host port **5433**; Langfuse service removed.
- Environment is read via `backend/core/config.py` (pydantic-settings). `JWT_SECRET` default is dev-only and logged as a warning.

### Added
- `make dev` one-command start; `make test`, `make test-live`, `make check-models`.
- `/health` checks DB + migration revision and LLM configuration; `?deep=true` makes a live LLM call.
- Smoke tests (upload → ask → correct answer), repair-loop and isolation tests.
- `docs/ARCHITECTURE_CURRENT.md`, `docs/DECISIONS.md`.

### Removed
- `backend/list_gemini.py` and the deprecated `google-generativeai` dependency (use `make check-models`).
