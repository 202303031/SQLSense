# Changelog

## [Unreleased] — v2 upgrade (`upgrade/sqlsense-v2`)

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
