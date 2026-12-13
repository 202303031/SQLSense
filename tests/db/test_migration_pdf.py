"""Migration e5f6a7b8c9d0 (PDF ingestion) up, down and up again, in a database of its own."""
import os
import subprocess
import sys

import psycopg
import pytest
from sqlalchemy.engine import make_url

from tests.conftest import ROOT, TEST_DB_URL

URL = make_url(TEST_DB_URL)
DB = f"{URL.database}_mig"
DB_URL = URL.set(database=DB).render_as_string(hide_password=False)
ADMIN = URL.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
PLAIN = URL.set(drivername="postgresql", database=DB).render_as_string(hide_password=False)


def alembic(*args: str) -> None:
    env = os.environ | {"MIGRATION_DATABASE_URL": DB_URL, "DATABASE_URL": DB_URL, "PYTHONPATH": ROOT}
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=os.path.join(ROOT, "backend"), env=env,
                   check=True, capture_output=True)


@pytest.fixture
def scratch_db():
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{DB}"')
    yield
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')


def state() -> dict:
    with psycopg.connect(PLAIN) as c:
        cols = {r[0] for r in c.execute("""SELECT table_name || '.' || column_name FROM information_schema.columns
                                           WHERE table_schema = 'public'""")}
        chunks = c.execute("SELECT to_regclass('public.document_chunks')").fetchone()[0]
        can_write = chunks and c.execute(
            "SELECT has_table_privilege('sqlsense_app', 'document_chunks', 'INSERT')").fetchone()[0]
        role = c.execute("SELECT count(*) FROM pg_roles WHERE rolname = 'sqlsense_app'").fetchone()[0]
    return {"source_kind": "datasources.source_kind" in cols, "source": "table_versions.source" in cols,
            "chunks": bool(chunks), "app_can_write": bool(can_write), "app_role": role == 1}


def test_upgrade_downgrade_upgrade(scratch_db):
    alembic("upgrade", "head")
    assert state() == {"source_kind": True, "source": True, "chunks": True, "app_can_write": True, "app_role": True}
    alembic("downgrade", "d1e2f3a4b5c6")
    assert state() == {"source_kind": False, "source": False, "chunks": False, "app_can_write": False, "app_role": True}
    alembic("upgrade", "head")
    assert state()["chunks"] and state()["app_can_write"]
