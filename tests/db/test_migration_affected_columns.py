"""Migration f1a2b3c4d5e6 (audit_log.affected_columns) up, down and up, in a database of its own."""
import psycopg

from tests.db.test_migration_pdf import PLAIN, alembic, scratch_db  # noqa: F401 (fixture)


def has_column() -> bool:
    with psycopg.connect(PLAIN) as c:
        return bool(c.execute("""SELECT 1 FROM information_schema.columns
                                 WHERE table_name = 'audit_log' AND column_name = 'affected_columns'""").fetchone())


def test_upgrade_downgrade_upgrade(scratch_db):  # noqa: F811
    alembic("upgrade", "head")
    assert has_column()
    alembic("downgrade", "e5f6a7b8c9d0")
    assert not has_column()
    alembic("upgrade", "head")
    assert has_column()
