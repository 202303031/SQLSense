"""Connections.

engine              the API runtime (`DATABASE_URL`, role `sqlsense_app`): app tables, uploads,
                    snapshots and confirmed writes. Never runs a read of user SQL.
sandbox_ro_engine   `sqlsense_sandbox_ro`: every read of user SQL (backend/safety/sandbox.py).
sandbox_rw_engine   `sqlsense_sandbox_rw`: preview dry runs, always rolled back.
"""
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

from backend.core.config import cfg, get_settings

_settings = get_settings()

engine = create_async_engine(_settings.database_url, echo=False, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False)


def _sandbox_engine(mode: str):
    # Small pools: the sandbox roles also have a CONNECTION LIMIT in the database.
    return create_async_engine(_settings.sandbox_url(mode), echo=False, pool_pre_ping=True,
                               pool_size=int(cfg("sandbox", "pool_size", default=5)),
                               max_overflow=int(cfg("sandbox", "max_overflow", default=5)))


sandbox_ro_engine = _sandbox_engine("ro")
sandbox_rw_engine = _sandbox_engine("rw")
SandboxRoSession = async_sessionmaker(bind=sandbox_ro_engine, expire_on_commit=False)
SandboxRwSession = async_sessionmaker(bind=sandbox_rw_engine, expire_on_commit=False)

Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
