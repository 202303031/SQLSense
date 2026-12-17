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
*Superseded in part by D24:* the comparison now runs on the sandbox connection, and snapshots
and staged uploads carry a durable `GRANT SELECT` to their owner's `_ro` role instead of a
per-transaction grant (the sandbox role could not grant, and must not be able to).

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

### D23. Login roles: the runtime is not a superuser
The API used to connect as `app_owner`, a superuser, and confine user SQL with `SET LOCAL ROLE`
plus a classifier. One classifier miss that reset the role would have landed in a superuser
session: every user's data, the audit log (a superuser can disable its triggers), files and
`COPY ... PROGRAM`. Now there are three login roles (migration `d1e2f3a4b5c6`):
`sqlsense_app` (runtime: NOSUPERUSER, NOBYPASSRLS, CREATEROLE for the per-user roles, DML on the
app tables, only INSERT/SELECT on `audit_log`, owner of user schemas and snapshots),
`sqlsense_sandbox_ro` and `sqlsense_sandbox_rw` (D24). The superuser is only used by Alembic
(`MIGRATION_DATABASE_URL`). The runtime is ADMIN on the per-user roles it creates and has
INHERIT + SET on `_rw` (snapshots, restores, uploads need the owner's privileges), nothing
usable on `_ro`. RLS tables get a policy for the runtime (it is not their owner any more).
`set_config()` is revoked from PUBLIC (granted back to the runtime and the history reader), so
no statement can reset its role through it, whatever the classifier says. Temporary tables are
revoked from PUBLIC. Roles and memberships are cluster-wide, so the downgrade revokes this
database's grants and leaves the roles (and the runtime's membership in the shared history
reader) in place; an existing role keeps its password unless `SQLSENSE_APP_PASSWORD` /
`SANDBOX_DB_PASSWORD` is set, so migrating one database cannot lock another out. Needs
PostgreSQL 16+ (`GRANT ... WITH INHERIT/SET`). Rejected: per-user login roles (a connection
pool per user); keeping a superuser runtime with more classifier rules (one layer, fails open).
The app still starts with a superuser `DATABASE_URL`, but warns and `/health` reports
`runtime_superuser`, so existing installs keep working until they switch.

### D24. Sandbox connections and limits the database enforces
Every read of user or LLM SQL (direct reads, agent EXPLAIN and execute, datasource preview,
change-report comparisons, preview samples) runs on a `sqlsense_sandbox_ro` connection, and
every preview dry run on `sqlsense_sandbox_rw`; `backend/safety/sandbox.py` is the only way in.
The sandbox roles have no privileges of their own and only SET (not INHERIT) membership in the
users' `_ro` / `_rw` roles, so leaving the user's role yields a role that can read nothing.
Role-level settings in this database: `default_transaction_read_only` (ro), `statement_timeout`
60 s (transactions ask for less, capped at it), `lock_timeout` 5 s,
`idle_in_transaction_session_timeout` 60 s, `temp_file_limit` 1 GB (superuser-only, so user SQL
cannot raise it), `work_mem` 64 MB, `CONNECTION LIMIT` 20. Each user may hold at most
`sandbox.max_concurrent_per_user` (2) sandbox transactions per API process; more get 429 (an NL
query gets an SSE error with stage `busy`, since its stream has already started). Residual
risk, accepted: one sandbox login serves all users, so a session that could run `SET ROLE`
could switch to another user's role. User SQL cannot: it is a single statement, SET is
rejected, `set_config` is revoked, and function calls are allowlisted (D25).

### D25. Allowlists replace the function blocklist
Probing showed the blocklist missed `pg_ls_waldir()`, `lo_get()`, `pg_file_write()`,
`pg_stat_get_activity()` and `txid_current()`, and catalog views were readable (other users'
table names via `pg_tables`). Now: functions sqlglot does not model (`exp.Anonymous`) must be on
`ALLOWED_FUNCTIONS` (string, math, date/time, aggregate, window, conditional, JSON, array,
formatting, `generate_series`, text search, ranges); modelled ones are refused if their class is
on a small deny set or they render to a `pg_*`, `lo_*`, `dblink*`, `txid_*`, `*_to_xml`,
`set_config`, `current_setting` or sequence function. Schema-qualified calls are judged by their
base name and allowed only for `pg_catalog`; casts to `reg*` types are refused (they reveal
whether another user's table exists). `safety.extra_allowed_functions` extends the list.
Tables: every relation a statement names (scope-aware: a CTE body does not see itself unless
RECURSIVE, so `WITH pg_tables AS (SELECT * FROM pg_tables)` still reads the catalog and is
refused) must be one of the user's own tables, and never a `pg_` name. Applies to reads,
previews and the agent. Rejection messages name the function or table. Rejected: revoking
catalog access from PUBLIC (breaks drivers and tools for little gain over the table allowlist).

### D26. Results are streamed and capped while reading
`executor.read` used `fetchmany()` on a client-side cursor (the driver had already materialised
the whole result) and the agent used `fetchall()`. Now every read goes through a server-side
cursor and stops at `row_limit + 1` rows or `sandbox.max_result_bytes` (20 MB, counted as
received); closing the cursor stops Postgres, so `SELECT generate_series(1, 1e9)` returns 1000
rows at once. Text cells longer than `sandbox.max_cell_chars` (10,000) are cut. Responses carry
`truncated` and `truncated_reason` (`row_limit` / `max_result_bytes` / `max_cell_chars`). The
agent's execute uses the same path, so UNION and CTE queries (which get no LIMIT added) are
capped too. Residual: a single huge value still reaches the driver whole before it is cut
(bounded by Postgres's 1 GB value limit and the statement timeout).

### D27. Confirmed writes stay on the runtime connection
A confirmed change, its snapshot, its new version and its audit row must commit atomically
(D17). Running the statement on a sandbox connection would split that across two transactions,
and two-phase commit needs `max_prepared_transactions`, off by default. So `executor.execute`
(and undo) still run on the runtime connection with `SET LOCAL ROLE u_<id>_rw`. That path only
ever runs SQL that passed the allowlisted classifier, the table allowlist and a sandbox dry run,
and that the user confirmed; its text is re-classified and hash-checked before it runs. After
the statement it checks `current_user` / `session_user` are still the user's `_rw` role and
the runtime login, otherwise it rolls everything back and logs a security event. Residual
risk, accepted and documented: a statement that escaped all of that would run with the
runtime's privileges (all users' data, but no superuser, no audit-log tampering, no files).

### D28. Downgrades never drop roles
Roles are cluster-wide: other databases on the same server (a second install, the test
database) may hold grants to them or use them, and `DROP ROLE` fails or breaks those. The
downgrade of `b7d2a9c4e611` used to run `DROP ROLE IF EXISTS sqlsense_history_reader`; it now
only drops its policies and revokes its grants, as `d1e2f3a4b5c6` already does for its roles.
The upgrade creates the role only if it is missing, so downgrading and upgrading again works.
A role left behind has no grants and cannot log in; removing it is a manual, deliberate step.

### D29. The frontend follows the contract; one session id per tab
The UI had been written against a mock (`frontend/src/api/mock.ts`) whose stream used
`status: "done"`, while the server sends `"completed"`, so answers never appeared. The mock
was deleted: `docs/api-contract.md` now documents every endpoint and the stream, and
`frontend/src/api/types.ts` mirrors it. The stream is handled by `step` (`answer` / `error`),
never by `status`; a stream that ends with neither is shown as cut off. Every request sends
`X-Session-Id`, a UUID kept in `sessionStorage`, so the audit log groups one tab's actions
(a new tab or a reload in a new tab is a new session; a reload in the same tab is not).

### D30. SQL cells ask the server what a statement is
A SQL cell calls `/api/sql/classify` first and lets the answer route it: READ runs on
`/api/sql/run`, anything else gets a `/api/sql/preview` dry run and waits for Confirm, and a
statement that is not allowed shows `denied_reason`. The browser never classifies SQL itself,
so it cannot drift from the server's classifier and policy (D25). The typed-table-name gate is
enforced by the server; the UI only keeps Confirm disabled until the text matches. After a
failed confirm the change request is read again, because expiry and failed executions change
its status on the server.

### D31. The agent has no checkpointer
The graph was compiled with LangGraph's `MemorySaver` and every request used a new `thread_id`,
so nothing ever read a checkpoint back (no interrupts, no resume, no multi-turn memory), while
`MemorySaver` kept every run's checkpoints in process memory for good (defect #11). A Postgres
checkpointer would fix "lost on restart" for state nobody needs. It would also write a row per
node step holding result rows, outside the per-user RLS and audit model. So the graph is
compiled without one. `/api/query` takes the final state from the run's own `on_chain_end`
event. The audit log and `query_runs` remain the record of a run. Revisit if conversations
span several requests. Its tables would then come from an Alembic migration, not
`checkpointer.setup()`.

### D32. The embedding model is a local file, never a runtime download
`SentenceTransformer("all-MiniLM-L6-v2")` downloaded the model from HuggingFace the first time
a request needed it (defect #10). An offline or rate-limited machine then retried the download
on every upload and question, and nothing reported it. Now `make models` (tools/fetch_model.py,
run by `make setup`) saves the model to `embedding.path` (`models/`, gitignored). The API loads
it only from there, with `local_files_only`, in a background thread at startup. If the files
are missing, embedding returns None and warns once, and the agent falls back to non-vector
table lookup as before. `/health` reports it as an optional check: a missing model is visible
(`ok: false`) but does not make the instance `degraded`/503, because the app still answers
questions without it. Rejected: failing startup without the model (retrieval degrades
gracefully), and keeping the HuggingFace cache as the source (a cold machine still downloads
during a request).

### D33. A PDF becomes SQL tables and text passages; retrieval picks the path
A PDF upload creates one datasource with a table per detected table and stores the text
outside the tables in `document_chunks` (about 1,000 characters each, never across pages, with
an embedding). Tables alone would drop most of what a report says. Text alone would leave the
numbers out of SQL, and the change reports, versions and undo built for tables. The agent was
SQL-only, so `understand` now also finds the nearest passages and compares distances: if the
datasource has no tables, or a passage is nearer the question than every table by more than
`agent.document_route_margin` (0.05 cosine distance, checked with all-MiniLM-L6-v2 in the
tests), the new `answer_document` node answers from the passages and cites pages; otherwise
SQL runs as before. Without embeddings, a datasource with tables stays on SQL and a text-only
one uses Postgres full-text search. The passages are wrapped as untrusted data in the prompt
and returned as `sources`, so every claim can be checked; without an LLM they are the answer.
No SQL runs on the document path, so its audit entry records the pages used instead.
Rejected: an LLM router (an extra call on every question, and no route at all without a key),
and a third composer mode (users would have to know where the answer is).

### D34. pdfplumber, ruled tables only, loaded through the CSV path
pdfplumber 0.11.11 (MIT; pdfminer.six, pypdfium2, Pillow; about 30 MB) was already pinned.
Rejected: PyMuPDF (AGPL, a problem for a network service) and camelot (OpenCV and Ghostscript
or PDFium, about 60 MB more, patchy upkeep, no better on ruled tables). Only pdfplumber's
default finder runs, which uses ruling lines: its whitespace strategy found "tables" in
ordinary prose, and a wrong table in SQL is worse than a missing one, whose text is still
searchable. The first row is the header. A table that starts a page, right after a page that
ended with a table with the same header, is merged into it (its repeated header dropped).
Without a repeated header, two tables stay apart rather than guessing. Each table is turned
into CSV and loaded by `ingest_csv` with `thousands=","`, so names, types, limits and all
later re-upload, version, change report and undo logic are the CSV ones. A table is keyed by
where it starts, `p<page>_<n>`. That key names the table (`<name>_p3_1`) and is stored in
`table_versions.source`, and re-uploading a PDF uses the table at the same position by default
(or `source_table`). A failing table fails the whole upload, so a datasource never has half a
PDF.

### D35. PDFs are parsed in a separate process with hard limits
pdfminer is pure Python. A crafted PDF can loop or inflate compressed streams to gigabytes
(the PDF version of a zip bomb), and code running in the API process cannot be stopped from
outside. Each upload therefore starts `python -I backend/ingest/pdf_extract.py`, which imports
nothing from the app (not torch), sends the PDF on stdin and reads JSON back. The parent kills
it after `ingest.pdf.timeout_seconds`; the child sets RLIMIT_CPU and, on Linux, RLIMIT_AS
(`memory_mb`; macOS does not enforce it, so there only the timeout and page caps apply). Caps
on size (20 MB), pages (100), tables, cells and text are checked as it goes. Encrypted PDFs
that open with an empty password are read, as viewers do. Ones that need a password, damaged
files and non-PDFs get a 400 with their own message. Parsing still happens within the
request: a job queue and polling UI would be new infrastructure for uploads that take seconds.
Revisit if large PDFs become common.

### D36. OCR is optional and gives text, never tables
Pages with images but no text layer are scans. With Tesseract installed (pytesseract 0.3.13
calls the binary), they are OCR'd at 200 dpi, up to `ocr_max_pages`, each with its own timeout,
and the text becomes passages marked `ocr` (the UI shows an OCR mark on such sources).
Rebuilding tables from OCR word boxes was rejected: misread digits and shifted columns would
go into SQL as data that looks exact. Like the embedding model (D32), Tesseract is optional.
Without it, scanned pages are listed as skipped with the reason, an upload with nothing else
is a 400 that says so, and `/health` reports `ocr` as an optional check.

### D37. Column impact comes from the statement, measured with its own expressions
A preview said how many rows a write touches, not which columns or what they become. The
columns come from the parsed statement:
- UPDATE: its SET targets. INSERT: its column list.
- ALTER: added, dropped, renamed and retyped columns.
- DELETE, TRUNCATE, DROP TABLE: every column.

For an UPDATE without FROM (the common, risky case), one read-only query on the user's sandbox
role evaluates each SET expression against the rows the WHERE matches:
`count(*) FILTER (WHERE col IS DISTINCT FROM expr)` (rows that really change, so
`SET x = x` counts 0), the values that would become NULL, and a 10-row sample with each new
value next to the old one. The expressions are the statement's own, so they already passed the
classifier's function and table checks.

Rejected: reading the new values back from the dry run with `RETURNING`. The rows have no key
to pair them with the old ones, and a dry run of a large UPDATE would send back every row. An
UPDATE with FROM lists its columns without counts, since its expressions depend on the join.

The audit log keeps the columns and counts (new nullable `affected_columns`; still
append-only), but not the expressions or sample values, so the log never becomes a copy of
the data.

### D38. Four access levels; risky changes need a second person, who never sees the data directly
Roles are viewer < editor < approver < admin, stored on the user and set by admins
(`ADMIN_EMAILS` still makes admins at registration). Existing `user` accounts became
`editor`, so nobody lost a permission.

A change waits for an approver when:
- its class is in `approval.required_for` (DANGEROUS and DDL by default), or
- it touches a column an admin protected.

Admins' own changes never wait, and nobody approves their own request. Ordinary WRITEs only
need the requester's confirmation, as before; otherwise every edit would queue.

The approver decides from the stored preview: affected columns and counts (D37), up to 10
sample rows, and the warnings. Users' data stays in private schemas, so an approver gets no
access to the requester's tables. Showing that small sample to the approver is the deliberate
exception: a decision without seeing the rows is a rubber stamp.

Approving runs the change as the requester, through the same executor path (snapshot, version,
undo), and only if a fresh dry run affects the same rows and the tables have the same sizes as
in the preview. Otherwise the request becomes `stale`, because the approver approved something
other than what would now happen.

Requests expire after `approval.ttl_hours` (24). Each step is in both users' append-only audit
logs.

Rejected:
- Approval for every write: too slow for the everyday case.
- Sharing schemas with approvers: it would break the per-user isolation (D23–D25).

Approvals are switched off in the older safety tests and on in the tests marked `approvals`.

### D39. The per-user log file is rendered from the audit log, not written to disk
Each user's log file of changes is produced on request from `audit_log`, which is
append-only, protected by row-level security and already records every step with its time,
SQL, affected columns (D37) and approver (D38).

Rejected: also appending to `logs/<user>.log` on the server. A second copy can drift from the
database, it isn't protected by RLS, it breaks with more than one API instance, and it leaves
users' SQL and data in plain files.

The file comes in two forms:
- CSV for spreadsheets, with the formula guard from Phase 6.
- Readable text: one line per entry with the details indented below, oldest first like any log.

It contains changes only unless asked for everything. A user gets theirs through the same RLS
session as `/api/history`; admins get anyone's.

### D40. Edit sessions work on copies in a per-user work schema and commit through the re-upload path
"Change things, then decide to commit or roll back" needs the originals untouched until the
decision. Holding one database transaction open across requests was rejected: it would hold
locks for minutes, die with the connection, and could not run the agent's reads.

Instead, starting a session copies the datasource's tables into `<schema>_work`:
- The schema is owned by the runtime. The copies belong to the user's `_rw` role, readable by
  `_ro`. `_rw` gets CREATE on the schema only while the copies are handed over, so session SQL
  cannot create tables there.
- Requests on that datasource run in a work scope, a context variable that
  `set_user_scope` turns into `search_path = <schema>_work, <schema>`. The same table names
  then resolve to the copies.
- Every existing path works unchanged in the scope: the allowlist, dry runs, column impact
  (D37), the agent and reads. A context variable rather than a new parameter on each call
  means no path can forget it. The executor sets the scope from the change request, not from
  the request, for a statement confirmed in a session.

Statements in a session are previewed and confirmed but neither versioned nor sent for
approval: only the scratch copy changes.

The decision moves to the commit, which stages each changed copy and goes through
`preview_replace`, the re-upload path. That gives:
- the change report (rows, columns, renames, broken saved queries),
- the approval rules (the session's DANGEROUS or DDL statements and protected columns count),
- the base-version conflict check, snapshot, version, and undo of the whole commit.

A commit is refused if the original changed outside the session (for example SQL without a
datasource, or an approved earlier request). A rejected or expired commit reopens the session
instead of losing the work.

Sessions are capped at the snapshot row limit (they are full copies) and roll back after
`work_session.idle_hours` without use. Re-upload is blocked while a session is open, and
deleting the datasource drops the copies.
