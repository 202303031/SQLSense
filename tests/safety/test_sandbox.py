"""User SQL runs on sandbox login roles that Postgres confines, whatever the classifier lets through.

Most checks here bypass the classifier on purpose: they run raw SQL on sandbox sessions to
show the database itself refuses.
"""
import time

import pytest
from sqlalchemy import text

from backend.core.config import APP_ROLE, SANDBOX_RO_ROLE, SANDBOX_RW_ROLE
from backend.db.database import AsyncSessionLocal, sandbox_ro_engine, sandbox_rw_engine
from backend.safety import executor, sandbox
from backend.safety.classifier import StatementClass as C, classify
from tests.conftest import ask, register, run_sql, upload_csv

DENIED = "permission denied|read-only transaction|must be owner|must be superuser"


async def new_user(client, name="employees"):
    h = await register(client)
    ds = await upload_csv(client, h, name=name)
    me = (await client.get("/api/auth/me", headers=h)).json()["user"]
    return h, ds, "u_" + me["id"].replace("-", "")


async def raw(session_factory, schema, stmt, prelude=()):
    """Run `stmt` (after `prelude`) in a fresh sandbox transaction; return the first row."""
    async with session_factory(schema) as s:
        for p in prelude:
            await s.execute(text(p))
        r = await s.execute(text(stmt))
        return r.first() if r.returns_rows else None


# ----------------------------------------------------------------------------- classifier

PROBES = [
    "SELECT pg_ls_waldir()", "SELECT lo_get(1)", "SELECT pg_file_write('a', 'b', false)",
    "SELECT * FROM pg_stat_get_activity(NULL)", "SELECT txid_current()",
    "SELECT set_config('role', 'none', true)", "SELECT current_setting('is_superuser')",
    "SELECT pg_catalog.pg_sleep(1)", "SELECT pg_read_file('/etc/passwd')", "SELECT nextval('s')",
    "SELECT query_to_xml('select 1', true, true, '')", "SELECT public.f(1)", "SELECT 'u_x.t'::regclass",
    "SELECT pg_terminate_backend(1)", "SELECT dblink('x', 'y')", "SELECT pg_advisory_lock(1)",
]

ANALYTIC = [
    "SELECT dept, count(*), avg(salary), percentile_cont(0.5) WITHIN GROUP (ORDER BY salary) FROM emp GROUP BY dept",
    "SELECT date_trunc('month', d), sum(x) FILTER (WHERE x > 0) OVER (PARTITION BY a ORDER BY d) FROM t",
    "SELECT to_char(d, 'YYYY-MM'), coalesce(a, 'x'), regexp_replace(a, 'x', 'y'), split_part(a, ',', 1) FROM t",
    "SELECT * FROM generate_series(1, 10) AS g", "SELECT jsonb_extract_path_text(j, 'a'), x::date, CAST(y AS numeric) FROM t",
    "SELECT extract(year FROM d), round(avg(x)::numeric, 2), pg_catalog.lower(a) FROM t GROUP BY 1, 3",
    "WITH r AS (SELECT a, row_number() OVER (ORDER BY a) AS rn FROM t) SELECT * FROM r WHERE rn <= 3",
    "SELECT a, lag(a) OVER (ORDER BY d), ntile(4) OVER (ORDER BY a), greatest(a, b), nullif(a, 0) FROM t",
    "SELECT string_agg(name, ', ' ORDER BY name), array_agg(DISTINCT x), now() - interval '1 day', age(d) FROM t",
    "SELECT repeat('x', 3), md5(a), length(a), upper(a), trim(a), substring(a FROM 1 FOR 2), position('a' IN a) FROM t",
    "SELECT CASE WHEN x > 1 THEN 'big' ELSE 'small' END, count(DISTINCT y), stddev(x), corr(x, y) FROM t GROUP BY 1",
]


@pytest.mark.parametrize("sql", PROBES)
def test_functions_outside_the_allowlist_are_rejected(sql):
    c = classify(sql)
    assert c.statement_class == C.REJECTED and "not allowed" in c.reasons[0]


async def test_rejections_say_why(client):
    h, ds, _ = await new_user(client)
    r = await run_sql(client, h, "SELECT set_config('role', 'none', true)", ds)
    assert r.status_code == 400 and r.json()["detail"] == "Function(s) not allowed: set_config"


@pytest.mark.parametrize("sql", ANALYTIC)
def test_ordinary_analytics_still_pass(sql):
    c = classify(sql)
    assert c.statement_class == C.READ, c.reasons


def test_allowlist_can_be_extended(monkeypatch):
    import backend.safety.classifier as classifier

    monkeypatch.setattr(classifier, "_allowed_functions",
                        lambda: classifier.ALLOWED_FUNCTIONS | {"my_func"})
    assert classify("SELECT my_func(1)").statement_class == C.READ


# ----------------------------------------------------------------------------- table allowlist

async def test_only_own_tables_can_be_named(client):
    h, ds, _ = await new_user(client)
    await new_user(client, name="secret_b")
    for sql in ["SELECT * FROM pg_tables", "SELECT usename FROM pg_user", "SELECT query FROM pg_stat_activity",
                "SELECT name, setting FROM pg_settings", "TABLE pg_user", "SELECT * FROM secret_b",
                "WITH pg_tables AS (SELECT * FROM pg_tables) SELECT * FROM pg_tables",
                "SELECT e.* FROM employees AS e JOIN pg_class AS c ON true"]:
        r = await run_sql(client, h, sql, ds)
        assert r.status_code == 400 and "Unknown table" in r.json()["detail"], (sql, r.text)
    r = await client.post("/api/sql/preview", headers=h, json={
        "sql": "INSERT INTO employees (name) SELECT tablename FROM pg_tables", "datasource_id": ds})
    assert r.status_code == 400 and "Unknown table" in r.json()["detail"]
    # A CTE in scope is not a table; one's own tables are fine.
    r = await run_sql(client, h, "WITH t AS (SELECT * FROM employees) SELECT count(*) FROM t", ds)
    assert r.status_code == 200 and r.json()["rows"] == [[3]]


# ----------------------------------------------------------------------------- DB-enforced

async def test_sandbox_ro_is_confined_by_the_database(client):
    # One sandbox login serves every user, so it may SET ROLE to any user's _ro role. User SQL
    # cannot: it is one statement, SET is rejected, and set_config is revoked (asserted below).
    _, _, schema = await new_user(client)
    _, _, other = await new_user(client)
    assert tuple(await raw(sandbox.ro_session, schema, "SELECT current_user, session_user")) == (f"{schema}_ro", SANDBOX_RO_ROLE)
    for stmt in ["DELETE FROM employees", "UPDATE employees SET salary = 0",
                 "SELECT set_config('role', 'none', true)", f"SELECT set_config('role', '{other}_ro', true)",
                 f"SET ROLE {APP_ROLE}", "SET ROLE sqlsense_history_reader", f"SET ROLE {schema}_rw",
                 "SELECT * FROM public.users",
                 "SELECT * FROM public.audit_log", f"SELECT * FROM {other}.employees", "SELECT * FROM pg_authid",
                 "SET temp_file_limit = '100GB'", "CREATE TEMP TABLE t (a int)"]:
        with pytest.raises(Exception, match=DENIED):
            await raw(sandbox.ro_session, schema, stmt)


async def test_leaving_the_user_role_on_the_sandbox_gains_nothing(client):
    _, _, schema = await new_user(client)
    assert (await raw(sandbox.ro_session, schema, "SELECT current_user", ["RESET ROLE"]))[0] == SANDBOX_RO_ROLE
    for stmt in [f"SELECT * FROM {schema}.employees", "SELECT * FROM public.users", "SELECT * FROM public.change_requests"]:
        with pytest.raises(Exception, match="permission denied"):
            await raw(sandbox.ro_session, schema, stmt, ["RESET ROLE"])


async def test_sandbox_rw_dry_runs_are_confined_too(client):
    h, ds, schema = await new_user(client)
    _, _, other = await new_user(client)
    async with sandbox.dryrun_session(schema) as s:
        assert (await s.execute(text("DELETE FROM employees"))).rowcount == 3  # rolled back on exit
    assert (await run_sql(client, h, "SELECT count(*) FROM employees", ds)).json()["rows"] == [[3]]
    for stmt in [f"SELECT set_config('role', '{other}_rw', true)", f"SET ROLE {APP_ROLE}", f"SET ROLE {schema}_ro",
                 f"SELECT * FROM {other}.employees",
                 f"DELETE FROM {other}.employees", "SELECT * FROM public.users", "CREATE TEMP TABLE t (a int)",
                 "SELECT set_config('role', 'none', true)", "INSERT INTO public.audit_log (id) VALUES ('x')"]:
        with pytest.raises(Exception, match=DENIED):
            await raw(sandbox.dryrun_session, schema, stmt)


async def test_limits_hold_even_if_the_transaction_sets_nothing():
    expected = {"statement_timeout": "1min", "temp_file_limit": "1GB", "lock_timeout": "5s",
                "idle_in_transaction_session_timeout": "1min", "work_mem": "64MB"}
    for eng, read_only in ((sandbox_ro_engine, "on"), (sandbox_rw_engine, "off")):
        async with eng.connect() as conn:  # a bare connection: none of sandbox.py's SET LOCALs
            got = {k: (await conn.execute(text(f"SHOW {k}"))).scalar() for k in expected}
            assert got == expected
            assert (await conn.execute(text("SHOW default_transaction_read_only"))).scalar() == read_only
            with pytest.raises(Exception, match="permission denied to set parameter"):
                await conn.execute(text("SET temp_file_limit = -1"))
    assert sandbox._timeout(10_000) == sandbox.TIMEOUT_CEILING_S


async def test_per_transaction_timeout_is_enforced(client):
    _, _, schema = await new_user(client)
    start = time.monotonic()
    with pytest.raises(Exception, match="statement timeout"):
        async with sandbox.ro_session(schema, timeout_s=1) as s:
            await s.execute(text("SELECT pg_sleep(3)"))  # raw: the classifier would reject pg_sleep
    assert time.monotonic() - start < 2.5


async def test_runtime_role_is_not_a_superuser(client):
    async with AsyncSessionLocal() as s:
        row = (await s.execute(text(
            "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))).one()
    assert tuple(row) == (APP_ROLE, False, False)
    for stmt in ["SELECT * FROM pg_authid", "DROP TABLE audit_log", "ALTER TABLE audit_log DISABLE TRIGGER ALL",
                 "COPY users TO PROGRAM 'true'", "CREATE ROLE sqlsense_probe SUPERUSER",
                 f"ALTER ROLE {SANDBOX_RO_ROLE} SET statement_timeout = 0", f"ALTER ROLE {SANDBOX_RW_ROLE} NOINHERIT"]:
        async with AsyncSessionLocal() as s:
            with pytest.raises(Exception, match=DENIED):
                await s.execute(text(stmt))
            await s.rollback()
    health = (await client.get("/health")).json()["checks"]
    assert health["db"]["runtime_superuser"] is False and health["db"]["runtime_role"] == APP_ROLE
    assert health["sandbox"] == {"ok": True, "ro": "ok", "rw": "ok"}


# ----------------------------------------------------------------------------- result caps

async def test_huge_results_stream_and_stop_at_the_row_limit(client):
    h, ds, _ = await new_user(client)
    start = time.monotonic()
    r = await run_sql(client, h, "SELECT generate_series(1, 100000000) AS n", ds)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row_count"] == 1000 and body["truncated"] and body["truncated_reason"] == "row_limit"
    assert time.monotonic() - start < 10


async def test_wide_results_stop_at_the_byte_cap(client):
    h, ds, _ = await new_user(client)
    r = await run_sql(client, h, "SELECT repeat('x', 100000) AS w FROM generate_series(1, 1000)", ds)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["truncated_reason"] == "max_result_bytes" and 0 < body["row_count"] < 1000
    assert all(len(row[0]) <= 10_001 for row in body["rows"])  # cells cut to max_cell_chars


async def test_agent_results_are_capped_whatever_the_query_shape(client, fake_llm):
    h, ds, _ = await new_user(client)
    # A UNION gets no LIMIT added by validate; the streaming cap still applies.
    fake_llm.queue.append("SELECT generate_series(1, 5000000) AS n FROM employees UNION ALL SELECT 1 FROM employees")
    answer = (await ask(client, h, ds, "everything"))[-1]
    assert answer["step"] == "answer", answer
    assert len(answer["payload"]["rows"]) == 1000 and answer["payload"]["truncated"] is True


async def test_concurrent_queries_per_user_are_capped(client):
    h, ds, schema = await new_user(client)
    with sandbox._slot(schema), sandbox._slot(schema):
        r = await run_sql(client, h, "SELECT 1", ds)
        assert r.status_code == 429
        other_h, other_ds, _ = await new_user(client)
        assert (await run_sql(client, other_h, "SELECT 1", other_ds)).status_code == 200  # per user
    assert (await run_sql(client, h, "SELECT 1", ds)).status_code == 200


# ----------------------------------------------------------------------------- confirmed writes

async def test_confirmed_write_that_changes_identity_is_rolled_back(client, monkeypatch):
    h, ds, _ = await new_user(client)
    p = (await client.post("/api/sql/preview", headers=h, json={
        "sql": "UPDATE employees SET salary = 1 WHERE id = 1", "datasource_id": ds})).json()
    monkeypatch.setattr(executor, "rw_role", lambda _schema: "someone_else")  # what the check expects
    r = await client.post(f"/api/sql/changes/{p['change_request_id']}/confirm", headers=h, json={"confirm": True})
    assert r.status_code == 400 and "security check failed" in r.json()["detail"]
    assert (await run_sql(client, h, "SELECT salary FROM employees WHERE id = 1", ds)).json()["rows"] == [[100]]
