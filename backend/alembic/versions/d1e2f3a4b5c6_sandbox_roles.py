"""Sandbox login roles: user SQL runs on confined roles, the runtime is not a superuser

Creates three login roles (if missing) and gives them exactly what they need in this database:

  sqlsense_app         the API runtime: DML on the app tables, INSERT/SELECT only on audit_log,
                       CREATE on the database (user schemas), CREATEROLE (per-user roles),
                       owner of the snapshot/staging tables. Not a superuser, no BYPASSRLS.
  sqlsense_sandbox_ro  every read of user SQL; SET-only membership in each u_<hex>_ro
  sqlsense_sandbox_rw  preview dry runs; SET-only membership in each u_<hex>_rw

Roles and role memberships are cluster-wide (other databases, e.g. the dev and test databases,
share them), so the downgrade revokes what this database granted, keeps sqlsense_app's membership
in sqlsense_history_reader, and never drops a role. Needs PostgreSQL 16+
(GRANT ... WITH INHERIT / SET) and must run as a superuser (MIGRATION_DATABASE_URL).

Revision ID: d1e2f3a4b5c6
Revises: c4e8f1a2b3d5
Create Date: 2026-12-13
"""
import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from backend.core.config import (APP_ROLE, DEV_APP_PASSWORD, DEV_SANDBOX_PASSWORD, SANDBOX_RO_ROLE,
                                 SANDBOX_RW_ROLE, get_settings)
from backend.db.isolation import SCHEMA_RE, SNAPSHOT_SCHEMA, membership_sql

revision: str = "d1e2f3a4b5c6"
down_revision: Union[str, Sequence[str], None] = "c4e8f1a2b3d5"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

READER = "sqlsense_history_reader"
SANDBOXES = (SANDBOX_RO_ROLE, SANDBOX_RW_ROLE)
# Session defaults for both sandbox roles in this database. temp_file_limit can only be changed
# by a superuser, so user SQL cannot raise it; backend/safety/sandbox.py caps per-transaction
# statement timeouts at the same 60 s (TIMEOUT_CEILING_S).
SANDBOX_SETTINGS = {
    "statement_timeout": "60s",
    "lock_timeout": "5s",
    "idle_in_transaction_session_timeout": "60s",
    "temp_file_limit": "1GB",
    "work_mem": "64MB",
}
SANDBOX_CONNECTION_LIMIT = 20

# Every app table the runtime reads and writes. A new table needs its own GRANT in its migration.
DML_TABLES = ("users", "datasources", "query_runs", "table_embeddings", "table_versions",
              "change_requests", "saved_queries")
RLS_TABLES = ("change_requests", "table_versions")  # RLS on since b7d2a9c4e611 (audit_log too)


def _q(conn, ident: str) -> str:
    return conn.execute(sa.text("SELECT quote_ident(:i)"), {"i": ident}).scalar()


def _role_exists(conn, role: str) -> bool:
    return bool(conn.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar())


def _login_role(conn, role: str, attrs: str, password: str | None, dev_password: str, env: str) -> None:
    """Create the role, or enforce its attributes if it exists. An existing role keeps its
    password unless one is set explicitly (other databases on the cluster may use it)."""
    if not _role_exists(conn, role):
        if not password:
            log.warning("%s is not set: %s gets the development password", env, role)
        op.execute(f"CREATE ROLE {role} LOGIN {attrs}")
        password = password or dev_password
    else:
        op.execute(f"ALTER ROLE {role} LOGIN {attrs}")
    if password:
        stmt = conn.execute(sa.text("SELECT format('ALTER ROLE %I PASSWORD %L', CAST(:r AS text), CAST(:p AS text))"),
                            {"r": role, "p": password}).scalar()
        conn.execute(sa.text(stmt.replace(":", "\\:")))


def _user_schemas(conn) -> list[str]:
    """Schemas of this database's users whose roles exist."""
    rows = conn.execute(sa.text("""
        SELECT u.schema_name FROM users u
        WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = u.schema_name || '_ro')
          AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = u.schema_name || '_rw')""")).scalars().all()
    return [s for s in rows if SCHEMA_RE.match(s)]


def _snapshot_owners(conn) -> list[tuple[str, str | None]]:
    """(table in sqlsense_snapshots, schema of the user it belongs to, if known)."""
    return conn.execute(sa.text(f"""
        SELECT pt.tablename, coalesce(us.schema_name, uc.schema_name)
        FROM pg_tables pt
        LEFT JOIN table_versions tv ON tv.snapshot_table = pt.tablename
        LEFT JOIN users us ON us.id = tv.user_id
        LEFT JOIN change_requests cr ON cr.preview IS NOT NULL
             AND cr.preview::jsonb ->> 'staged_table' = pt.tablename
        LEFT JOIN users uc ON uc.id = cr.user_id
        WHERE pt.schemaname = '{SNAPSHOT_SCHEMA}'""")).all()


def upgrade() -> None:
    conn = op.get_bind()
    version = int(conn.execute(sa.text("SHOW server_version_num")).scalar())
    if version < 160000:
        raise RuntimeError(f"SQLSense needs PostgreSQL 16 or newer (role grant options); this server is {version}")
    if not conn.execute(sa.text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
        raise RuntimeError("Run this migration as a superuser: set MIGRATION_DATABASE_URL to the database owner")
    db = _q(conn, conn.execute(sa.text("SELECT current_database()")).scalar())
    settings = get_settings()

    # --- login roles
    _login_role(conn, APP_ROLE, "NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS INHERIT",
                settings.sqlsense_app_password, DEV_APP_PASSWORD, "SQLSENSE_APP_PASSWORD")
    for role in SANDBOXES:
        _login_role(conn, role, "NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS NOINHERIT "
                    f"CONNECTION LIMIT {SANDBOX_CONNECTION_LIMIT}",
                    settings.sandbox_db_password, DEV_SANDBOX_PASSWORD, "SANDBOX_DB_PASSWORD")
        for key, value in SANDBOX_SETTINGS.items():
            op.execute(f"ALTER ROLE {role} IN DATABASE {db} SET {key} = '{value}'")
    op.execute(f"ALTER ROLE {SANDBOX_RO_ROLE} IN DATABASE {db} SET default_transaction_read_only = on")

    # --- database and app tables
    op.execute(f"GRANT CONNECT, CREATE, TEMPORARY ON DATABASE {db} TO {APP_ROLE}")
    op.execute(f"GRANT CONNECT ON DATABASE {db} TO {SANDBOX_RO_ROLE}, {SANDBOX_RW_ROLE}")
    op.execute(f"REVOKE TEMPORARY ON DATABASE {db} FROM PUBLIC")  # no temp tables for the sandbox
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    for t in DML_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON alembic_version TO {APP_ROLE}")
    # Append-only for the runtime too: it is not the owner, so it cannot disable the triggers.
    op.execute(f"GRANT SELECT, INSERT ON audit_log TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    # Tables with RLS show a non-owner nothing without a policy; the runtime sees every row.
    for t in RLS_TABLES:
        op.execute(f"CREATE POLICY {t}_runtime ON {t} TO {APP_ROLE} USING (true) WITH CHECK (true)")
    op.execute(f"CREATE POLICY audit_log_runtime_read ON audit_log FOR SELECT TO {APP_ROLE} USING (true)")
    op.execute(f"CREATE POLICY audit_log_runtime_insert ON audit_log FOR INSERT TO {APP_ROLE} WITH CHECK (true)")
    op.execute(f"GRANT {READER} TO {APP_ROLE} WITH INHERIT FALSE, SET TRUE")

    # Resetting the role from inside a statement (set_config('role', ...)) is closed in the
    # database, not only by the classifier. The history reader sets its user id with it.
    op.execute("REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) TO {APP_ROLE}, {READER}")

    # --- users: the runtime owns their schemas; memberships as in backend/db/isolation.py
    for schema in _user_schemas(conn):
        op.execute(f"ALTER SCHEMA {schema} OWNER TO {APP_ROLE}")
        for stmt in membership_sql(schema):
            op.execute(stmt)

    # --- snapshots and staged uploads: owned by the runtime, readable by their owner's _ro only
    op.execute(f"GRANT USAGE ON SCHEMA {SNAPSHOT_SCHEMA} TO {APP_ROLE} WITH GRANT OPTION")
    op.execute(f"GRANT CREATE ON SCHEMA {SNAPSHOT_SCHEMA} TO {APP_ROLE}")
    for table, schema in _snapshot_owners(conn):
        rel = f"{SNAPSHOT_SCHEMA}.{_q(conn, table)}"
        op.execute(f"ALTER TABLE {rel} OWNER TO {APP_ROLE}")
        if schema and SCHEMA_RE.match(schema) and _role_exists(conn, f"{schema}_ro"):
            op.execute(f"GRANT SELECT ON {rel} TO {schema}_ro")


def downgrade() -> None:
    conn = op.get_bind()
    db = _q(conn, conn.execute(sa.text("SELECT current_database()")).scalar())
    schemas = _user_schemas(conn)
    user_roles = [f"{s}_{m}" for s in schemas for m in ("ro", "rw")]

    # Memberships in this database's per-user roles, whoever granted them (the runtime grants
    # some itself). Sandbox grants first: they depend on the runtime's. Memberships are
    # cluster-wide: sqlsense_app keeps sqlsense_history_reader, which other databases rely on.
    if user_roles:
        targets = ", ".join(f"'{r}'" for r in user_roles)
        members = ", ".join(f"'{r}'" for r in (*SANDBOXES, APP_ROLE))
        op.execute(f"""DO $$ DECLARE r record; n int := 0; BEGIN
      LOOP
        SELECT ro.rolname AS role, m.rolname AS member, g.rolname AS grantor INTO r
        FROM pg_auth_members a JOIN pg_roles ro ON ro.oid = a.roleid
        JOIN pg_roles m ON m.oid = a.member JOIN pg_roles g ON g.oid = a.grantor
        WHERE m.rolname IN ({members}) AND ro.rolname IN ({targets})
        ORDER BY m.rolname = '{APP_ROLE}' LIMIT 1;
        EXIT WHEN NOT FOUND;
        n := n + 1;
        IF n > 100000 THEN RAISE EXCEPTION 'could not revoke % from %', r.role, r.member; END IF;
        EXECUTE format('REVOKE %I FROM %I GRANTED BY %I CASCADE', r.role, r.member, r.grantor);
      END LOOP; END $$""")

    # Everything the runtime owns here goes back to the migrating owner (DB-local objects only).
    op.execute(f"REASSIGN OWNED BY {APP_ROLE} TO CURRENT_USER")
    for table, _schema in _snapshot_owners(conn):
        rel = f"{SNAPSHOT_SCHEMA}.{_q(conn, table)}"
        for (grantee,) in conn.execute(sa.text(
                "SELECT grantee FROM information_schema.role_table_grants "
                "WHERE table_schema = :s AND table_name = :t AND grantee LIKE 'u\\_%\\_ro'"),
                {"s": SNAPSHOT_SCHEMA, "t": table}).all():
            op.execute(f"REVOKE ALL ON {rel} FROM {_q(conn, grantee)}")
    op.execute(f"REVOKE ALL ON SCHEMA {SNAPSHOT_SCHEMA} FROM {APP_ROLE} CASCADE")
    # Snapshot-schema USAGE for the _ro roles, as c4e8f1a2b3d5 left it (the cascade may have taken it).
    for schema in schemas:
        op.execute(f"GRANT USAGE ON SCHEMA {SNAPSHOT_SCHEMA} TO {schema}_ro")

    op.execute("GRANT EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) TO PUBLIC")
    op.execute(f"REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM {APP_ROLE}, {READER}")
    for t in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {t}_runtime ON {t}")
    op.execute("DROP POLICY IF EXISTS audit_log_runtime_read ON audit_log")
    op.execute("DROP POLICY IF EXISTS audit_log_runtime_insert ON audit_log")
    for t in (*DML_TABLES, "alembic_version", "audit_log"):
        op.execute(f"REVOKE ALL ON {t} FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL ON SCHEMA public FROM {APP_ROLE}")
    op.execute(f"GRANT TEMPORARY ON DATABASE {db} TO PUBLIC")
    op.execute(f"REVOKE ALL ON DATABASE {db} FROM {APP_ROLE}, {SANDBOX_RO_ROLE}, {SANDBOX_RW_ROLE}")
    for role in SANDBOXES:
        op.execute(f"ALTER ROLE {role} IN DATABASE {db} RESET ALL")
    # The roles themselves stay: they are cluster-wide and other databases may use them.
