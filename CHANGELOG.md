# Changelog

## [Unreleased] — v2 upgrade (`upgrade/sqlsense-v2`)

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
