"""Migration a2b3c4d5e6f7 (access levels and approvals) up, down and up, in a database of its own."""
import psycopg

from tests.db.test_migration_pdf import PLAIN, alembic, scratch_db  # noqa: F401 (fixture)


def state() -> dict:
    with psycopg.connect(PLAIN) as c:
        cols = {r[0] for r in c.execute("""SELECT column_name FROM information_schema.columns
                                           WHERE table_name = 'change_requests'""")}
        table = c.execute("SELECT to_regclass('public.protected_columns')").fetchone()[0]
        default = c.execute("""SELECT column_default FROM information_schema.columns
                               WHERE table_name = 'users' AND column_name = 'role'""").fetchone()[0]
        role = c.execute("SELECT count(*) FROM pg_roles WHERE rolname = 'sqlsense_app'").fetchone()[0]
    return {"approval": "approval_status" in cols, "protected": bool(table), "default": default.split("::")[0],
            "app_role": role == 1}


def test_upgrade_downgrade_upgrade(scratch_db):  # noqa: F811
    alembic("upgrade", "head")
    assert state() == {"approval": True, "protected": True, "default": "'editor'", "app_role": True}
    alembic("downgrade", "f1a2b3c4d5e6")
    assert state() == {"approval": False, "protected": False, "default": "'user'", "app_role": True}
    alembic("upgrade", "head")
    assert state()["approval"]
