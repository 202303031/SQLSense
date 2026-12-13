# Decisions

Each entry: what was chosen, what was rejected, why.

### D1. Extend the existing FastAPI + LangGraph + Postgres stack
Chose to keep the stack. Rejected a rewrite. The architecture is sound; the failures are
drift and unfinished wiring, not design.

### D2. Replace passlib with direct `bcrypt`
passlib is unmaintained and crashes with bcrypt ≥ 4.1. Direct `bcrypt.hashpw/checkpw` is
three lines and has no wrapper to rot. Existing hashes stay valid (same `$2b$` format).

### D3. Pin Python 3.12 and exact dependency versions
The machine default is Python 3.15, ahead of several ML wheels (torch). 3.12 has wheels for
everything. Exact pins in `backend/requirements.txt` (rejected `>=` ranges, which caused the
original breakage).

### D4. Drop Langfuse from docker-compose; tracing optional via env
Langfuse v3 needs ClickHouse, Redis and S3, and the old compose shared the app database.
Rejected pinning Langfuse v2 (end-of-life). Tracing is opt-in via `LANGSMITH_TRACING`/env.

### D5. Postgres on host port 5433 in docker-compose
A Postgres.app server already owns 5432 on the dev machine, so `localhost:5432` silently
hit the wrong server (`role "app_owner" does not exist`). Rejected stopping the local server
(not ours to touch). Port is overridable with `POSTGRES_PORT`.

### D6. LLM chain: skip dead models instead of retrying them
Groq retired `qwen/qwen3.6-27b`; the old wrapper spent a retry plus exponential backoff on it
every call. Now NotFound/Auth/BadRequest drop the model for that call, transient errors
rotate to the next model, and models without a configured key are skipped. Replaced the
Groq model with `openai/gpt-oss-120b` (production tier, less churn than preview models).
`make check-models` verifies names against the providers.

### D7. Repair goes straight back to validation
The old graph routed `repair -> generate`, which regenerated SQL from scratch and threw the
repaired query away. Now `repair -> validate`; the attempt cap is checked on every error edge.

### D8. Tests use a fake LLM and a throw-away database
Deterministic `FakeLLM` (tests/conftest.py) so CI needs no keys and results are stable; a
`live`-marked test exercises real providers via `make test-live`. The test DB
(`TEST_DATABASE_URL`) is dropped and re-migrated each session. Per-user roles are cluster-wide
and are deliberately not cleaned up, so tests can never drop a dev user's role.

### D9. Embeddings degrade instead of failing
The embedding model loads lazily; if it can't (offline), tables are stored without vectors and
`understand` falls back to all tables of the datasource. Upload no longer needs network at import.

### D10. Classify with sqlglot, then execute the re-rendered SQL
Every statement is parsed once and the *normalized* output is what runs, so the classified
statement and the executed statement cannot differ (comment tricks, multi-statement payloads).
The whole tree is walked: `WITH d AS (DELETE …) SELECT` and `SELECT … INTO` both parse as
SELECT at the top. Rejected: regex/keyword checks (trivially bypassed), and trusting the LLM
prompt "only SELECT". Schema-qualified names are rejected outright; user SQL never needs them.

### D11. Preview by dry run, not by rewriting to COUNT(*)
The statement really runs as the user's read-write role inside a transaction that is rolled
back, and `rowcount` is the affected-row count. Rejected `SELECT COUNT(*) … WHERE` rewrites:
they get joins, `USING`, subqueries and `INSERT … SELECT` wrong. Cost: sequences advance during
a dry run. A WHERE that matches every row is escalated to DANGEROUS.

### D12. Undo = table-level snapshots tied to versions
Before a change, the live table is copied (`CREATE TABLE … AS TABLE`) into the private
`sqlsense_snapshots` schema, in the same transaction as the change. Undo restores it: rows only
if the structure is unchanged (keeps indexes and grants), otherwise rebuild plus saved index
definitions. Rejected row-level before-images: uploaded CSV tables have no primary key, so
UPDATEs can't be mapped back to rows. Limits: tables > `snapshot_max_rows` (2M) can still be
changed but without undo (the user is told and must type the table name); the newest 20
snapshots per table are kept for at most 30 days. Only the newest change on a table can be
undone (stack order), so an undo never silently discards later changes.

### D13. Per-user read-write role owns the user's tables
Writes and DDL run as `u_<id>_rw`, which owns the tables (DROP/ALTER/CREATE INDEX need
ownership) and has no rights outside its schema; reads stay on `u_<id>_ro`. Snapshots and
version bookkeeping run as the app owner in the same transaction. Rejected running writes as
the app owner (one bug away from touching every user's data).

### D14. Policy: who may run what
READ runs directly. WRITE needs preview + confirm. Every-row DML needs the table name typed.
DDL is admin-only by default (`safety.users_can_run_ddl`), DROP/TRUNCATE/ALTER admin-only plus
the typed table name. Admins come from `ADMIN_EMAILS`; rejected "first user is admin", which is
unsafe on any shared deployment. Table renames and unnamed indexes are rejected for now.

### D15. ChangeRequest (mutable) is separate from the audit log (append-only)
A preview creates a short-lived ChangeRequest (15 min) that is the confirmation token: it binds
user, exact SQL hash and preview result. The audit log (Phase 3) records events and is never
updated.

### D16. Audit log: append-only by trigger, isolation by row-level security
`audit_log` has BEFORE UPDATE/DELETE and BEFORE TRUNCATE triggers that raise, so not even app
code running as the table owner can edit history. User-facing history queries run as
`sqlsense_history_reader` with an RLS policy `user_id = current_setting('sqlsense.user_id')`,
so a query that forgets its WHERE clause still only returns the caller's rows (tested).
Rejected: filtering in the API only (one missed filter leaks everything). Admin views run as
the owner, which bypasses RLS, behind a `require_admin` dependency.

### D17. What gets logged, and in which transaction
Reads, NL queries, uploads, previews (and refused previews), confirmations, executions,
rejections and undos. A successful change writes its audit row *inside* the change's
transaction, so a change can never commit without its log entry. Failures are logged in a
separate transaction after the rollback (`rolled_back` with the error). The UI's session id is
taken from an optional `X-Session-Id` header.

### D18. Every table version carries a profile
`record_version` profiles the table (row count, per-column null rate, distinct count,
uniqueness, numeric/temporal min/max/mean, duplicate rows, 0–100 quality score) in one aggregate
query and stores it on `table_versions.profile`. Change detection then compares two stored
profiles instead of re-scanning both tables. Tables over 1M rows are profiled on a
TABLESAMPLE (`sampled: true`). Profiling runs in a savepoint: if it fails (e.g. an odd column
type), the change still commits, just without a profile. Versions recorded before Phase 4 are
profiled on demand when a report needs them. The quality score is a rough guide (missing
values, duplicate rows, constant columns), not a grade.

### D19. Rename detection is a scored guess, never an automatic rewrite of data
A removed and an added column of the same type family are paired as "probably renamed" when
0.5·name similarity + 0.3·profile similarity + 0.2·same position ≥ 0.5 (greedy one-to-one).
The only thing done automatically with a rename is *proposing* a rewritten saved query, and
only if that rewrite passes EXPLAIN on the new data. The user applies it (PATCH). Rejected:
asking the LLM to repair saved queries (non-deterministic, and a wrong "fix" that runs is worse
than a query that fails loudly).

### D20. Old-vs-new query comparison runs as the user's read-only role
Re-validation rewrites the query's table references (sqlglot) to point at the snapshot or
staged copy, then runs it as `u_<id>_ro` in a READ ONLY transaction with a 5 s timeout. That
role cannot read `sqlsense_snapshots` tables, so the transaction first GRANTs SELECT on the one
relation it needs; the grant is rolled back with the transaction and is never visible to any
other session. `_ro` roles get USAGE (name lookup only) on the snapshot schema. Results are
compared by row count plus an order-independent md5 of the rows. Rejected: running the
comparison as the app owner (it can read every user's schema).

### D21. Re-upload is a change request like any other write
`POST /api/datasources/{id}/reupload` loads the CSV into a staging table in
`sqlsense_snapshots` and returns the change report plus a ChangeRequest of kind
`replace_table`. Confirming goes through `executor.execute`, so the replace is snapshotted,
versioned (`action = reupload`), audited in the same transaction and undoable. Same columns:
rows are swapped (indexes and grants kept). Different columns: the table is rebuilt and old
indexes are re-created where their columns still exist. Rejection, expiry and failure drop the
staged table. The preview pins the table version it was compared against; if the table changed
before confirmation, confirming is refused (409) because the report no longer describes the
change. Any user may re-upload their own tables (it is what upload already allows); a
breaking change (columns removed/renamed/retyped, or a saved query breaks) or a table too big
to snapshot needs the table name typed, like other destructive statements.

### D22. Saved-query status is only written for the live version
A report on a staged re-upload or an old version is a "what if"; only a report whose new side
is the live table updates `saved_queries.last_status` (`ok` / `changed` / `broken`).
Recent queries are taken from the user's own audit log (through the RLS reader), deduplicated,
newest 20 that read the table.
