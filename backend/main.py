import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.api import admin, approvals, auth, datasources, history, insights, practice, query, sql, work_sessions
from backend.core import llm
from backend.core.config import DEV_JWT_SECRET, cfg, get_settings
from backend.db.database import engine, sandbox_ro_engine, sandbox_rw_engine
from backend.ingest import embedding, pdf_extract

log = logging.getLogger("sqlsense")
settings = get_settings()
if settings.jwt_secret == DEV_JWT_SECRET:
    log.warning("JWT_SECRET is not set; using an insecure development secret")

RUNTIME_SUPERUSER_WARNING = (
    "DATABASE_URL logs in as a superuser (%s). User SQL still runs on the sandbox roles, but the "
    "runtime can bypass the audit log's protections. Point DATABASE_URL at sqlsense_app and "
    "MIGRATION_DATABASE_URL at the owner; see README, 'Database roles'.")


async def runtime_role() -> tuple[str, bool]:
    async with engine.connect() as conn:
        row = (await conn.execute(text(
            "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user"))).one()
    return row[0], bool(row[1])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        name, is_super = await asyncio.wait_for(runtime_role(), timeout=5)
        if is_super:
            log.warning(RUNTIME_SUPERUSER_WARNING, name)
    except Exception as e:  # the DB may be down at startup; /health reports it
        log.warning("could not check the runtime database role: %s", e)
    if not embedding.model_present():
        log.warning("embedding model missing at %s: run `make models` (table lookup falls back to "
                    "non-vector matching)", embedding.model_path())
    elif cfg("embedding", "warm_on_start", default=True):
        _app.state.embedding_warmup = asyncio.create_task(asyncio.to_thread(embedding.warm))  # keep a reference
    yield


app = FastAPI(title="SQLSense API", version="2.0.0-dev", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
for r in (admin, approvals, auth, datasources, history, insights, practice, query, sql, work_sessions):
    app.include_router(r.router)


@app.get("/health")
async def health(deep: bool = False):
    """DB connectivity always; LLM config always; a live 1-token LLM call only with ?deep=true."""
    checks: dict = {}
    try:
        async with engine.connect() as conn:
            await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=5)
            rev = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        name, is_super = await runtime_role()
        checks["db"] = {"ok": True, "migration": rev, "runtime_role": name, "runtime_superuser": is_super}
    except Exception as e:
        checks["db"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}

    checks["sandbox"] = {"ok": True}
    for mode, eng in (("ro", sandbox_ro_engine), ("rw", sandbox_rw_engine)):
        try:
            async with eng.connect() as conn:
                await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=5)
            checks["sandbox"][mode] = "ok"
        except Exception as e:
            checks["sandbox"].update({"ok": False, mode: f"{type(e).__name__}: {str(e)[:200]}"})

    models = llm.available_models()
    checks["llm"] = {"ok": bool(models), "models": models}
    if deep and models:
        try:
            resp = await llm.acompletion(messages=[{"role": "user", "content": "Reply with: ok"}])
            checks["llm"].update(ok=True, live=True, model_used=resp._meta_model_used)
        except Exception as e:
            checks["llm"].update(ok=False, live=True, error=str(e)[:300])

    # Optional: without the model, table lookup falls back to non-vector matching.
    checks["embedding"] = await asyncio.to_thread(embedding.status, deep)
    checks["embedding"]["required"] = False
    # Optional: without Tesseract, scanned PDF pages are skipped and the upload says so.
    checks["ocr"] = await asyncio.to_thread(pdf_extract.ocr_status)
    checks["ocr"]["required"] = False

    ok = all(c["ok"] for c in checks.values() if c.get("required", True))
    return JSONResponse({"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)
