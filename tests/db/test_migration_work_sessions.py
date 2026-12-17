"""Migration b3c4d5e6f7a8 (edit sessions) up, down and up, in a database of its own."""
import psycopg

from tests.db.test_migration_pdf import PLAIN, alembic, scratch_db  # noqa: F401 (fixture)

WORK = "u_" + "ab" * 16 + "_work"


def state() -> dict:
    with psycopg.connect(PLAIN) as c:
        table = c.execute("SELECT to_regclass('public.work_sessions')").fetchone()[0]
        work = c.execute("SELECT count(*) FROM pg_namespace WHERE nspname = %s", (WORK,)).fetchone()[0]
        role = c.execute("SELECT count(*) FROM pg_roles WHERE rolname = 'sqlsense_app'").fetchone()[0]
    return {"table": bool(table), "work_schema": work == 1, "app_role": role == 1}


def test_upgrade_downgrade_upgrade(scratch_db):  # noqa: F811
    alembic("upgrade", "head")
    with psycopg.connect(PLAIN, autocommit=True) as c:  # a working copy left behind
        c.execute(f"CREATE SCHEMA {WORK}")
        c.execute(f"CREATE TABLE {WORK}.t (a int)")
    assert state() == {"table": True, "work_schema": True, "app_role": True}
    alembic("downgrade", "a2b3c4d5e6f7")
    assert state() == {"table": False, "work_schema": False, "app_role": True}
    alembic("upgrade", "head")
    assert state()["table"]
