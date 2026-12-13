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
