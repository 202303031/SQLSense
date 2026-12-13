import asyncio
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.api import auth, datasources, history, insights, practice, query, sql
from backend.core import llm
from backend.core.config import DEV_JWT_SECRET, get_settings
from backend.db.database import engine

log = logging.getLogger("sqlsense")
settings = get_settings()
if settings.jwt_secret == DEV_JWT_SECRET:
    log.warning("JWT_SECRET is not set; using an insecure development secret")

app = FastAPI(title="SQLSense API", version="2.0.0-dev")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
for r in (auth, datasources, history, insights, practice, query, sql):
    app.include_router(r.router)


@app.get("/health")
async def health(deep: bool = False):
    """DB connectivity always; LLM config always; a live 1-token LLM call only with ?deep=true."""
    checks: dict = {}
    try:
        async with engine.connect() as conn:
            await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=5)
            rev = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        checks["db"] = {"ok": True, "migration": rev}
    except Exception as e:
        checks["db"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}

    models = llm.available_models()
    checks["llm"] = {"ok": bool(models), "models": models}
    if deep and models:
        try:
            resp = await llm.acompletion(messages=[{"role": "user", "content": "Reply with: ok"}])
            checks["llm"].update(ok=True, live=True, model_used=resp._meta_model_used)
        except Exception as e:
            checks["llm"].update(ok=False, live=True, error=str(e)[:300])

    ok = all(c["ok"] for c in checks.values())
    return JSONResponse({"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)
