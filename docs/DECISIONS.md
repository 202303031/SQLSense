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
