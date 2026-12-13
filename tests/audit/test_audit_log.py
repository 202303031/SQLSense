"""Phase 3: every query is logged, the log is append-only, and users only see their own rows."""
import csv
import io

import pytest
from sqlalchemy import select, text

from backend.audit import log as audit
from backend.db.database import AsyncSessionLocal
from backend.db.models import AuditLog
from tests.conftest import admin_session, ask, make_admin, register, run_sql, upload_csv

CSV = b"id,name,salary\n1,ann,100\n2,bob,200\n3,cy,300\n"


async def user_with_data(client):
    h = await register(client)
    ds = await upload_csv(client, h, body=CSV)
    return h, ds


async def history(client, h, **params):
    r = await client.get("/api/history", headers=h, params=params)
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def do_write(client, h, ds, sql):
    p = (await client.post("/api/sql/preview", headers=h, json={"sql": sql, "datasource_id": ds})).json()
    return p, await client.post(f"/api/sql/changes/{p['change_request_id']}/confirm", headers=h,
                                json={"confirm": True, "confirm_phrase": p["target_tables"][0]})


async def test_reads_and_nl_queries_are_logged(client):
    h, ds = await user_with_data(client)
    await run_sql(client, h, "SELECT count(*) FROM employees", ds)
    await ask(client, h, ds, "What is the average salary?")
    items = await history(client, h)
    nl = next(i for i in items if i["action_type"] == "nl_query")
    assert nl["original_nl_request"] == "What is the average salary?" and nl["status"] == "executed"
    assert "avg" in nl["final_sql_executed"].lower() and nl["model_used"] == "fake/test"
    rd = next(i for i in items if i["action_type"] == "sql_read")
    assert rd["statement_class"] == "READ" and rd["rows_affected"] == 1


async def test_write_lifecycle_is_logged_with_snapshot_refs(client):
    h, ds = await user_with_data(client)
    p, r = await do_write(client, h, ds, "UPDATE employees SET salary = 1 WHERE id = 1")
    assert r.status_code == 200
    trail = [(i["action_type"], i["status"]) for i in await history(client, h) if i["change_request_id"] == p["change_request_id"]]
    assert trail == [("execute", "executed"), ("execute", "confirmed"), ("preview", "previewed")]
    executed = (await history(client, h, status="executed", action_type="execute"))[0]
    assert executed["before_snapshot_ref"] and executed["after_version_ref"] and executed["undo_available"] is True
    assert executed["target_table"] == "employees" and executed["rows_affected"] == 1


async def test_failed_and_refused_writes_are_logged(client):
    h, ds = await user_with_data(client)
    r = await client.post("/api/sql/preview", headers=h, json={"sql": "DROP TABLE employees", "datasource_id": ds})
    assert r.status_code == 403
    r = await run_sql(client, h, "DELETE FROM employees WHERE id = 1")
    assert r.status_code == 400
    failed = await history(client, h, status="failed")
    assert {(i["action_type"], i["statement_class"]) for i in failed} >= {("preview", "DANGEROUS"), ("sql_read", "WRITE")}


async def test_rolled_back_write_is_logged(client):
    h, ds = await user_with_data(client)
    p = (await client.post("/api/sql/preview", headers=h, json={
        "sql": "UPDATE employees SET salary = salary / (id - 1) WHERE name = 'bob'", "datasource_id": ds})).json()
    me = (await client.get("/api/auth/me", headers=h)).json()["user"]
    async with AsyncSessionLocal() as s:
        sch = (await s.execute(text("SELECT schema_name FROM users WHERE id = :u"), {"u": me["id"]})).scalar()
        await s.execute(text(f"UPDATE {sch}.employees SET id = 1 WHERE name = 'bob'"))
        await s.commit()
    await client.post(f"/api/sql/changes/{p['change_request_id']}/confirm", headers=h, json={"confirm": True})
    rb = await history(client, h, status="rolled_back")
    assert len(rb) == 1 and "division by zero" in rb[0]["error"]


async def test_log_is_append_only_in_the_database(client):
    h, ds = await user_with_data(client)
    await run_sql(client, h, "SELECT 1", ds)
    for stmt in ["UPDATE audit_log SET status = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"]:
        # Even the owner (a superuser) is stopped by the triggers...
        async with admin_session() as s:
            with pytest.raises(Exception, match="append-only"):
                await s.execute(text(stmt))
            await s.rollback()
        # ...and the runtime role is not even allowed to try.
        async with AsyncSessionLocal() as s:
            with pytest.raises(Exception, match="permission denied"):
                await s.execute(text(stmt))
            await s.rollback()
    for stmt in ["ALTER TABLE audit_log DISABLE TRIGGER ALL", "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update",
                 "DROP TABLE audit_log"]:
        async with AsyncSessionLocal() as s:
            with pytest.raises(Exception, match="must be owner|permission denied"):
                await s.execute(text(stmt))
            await s.rollback()


async def test_rls_hides_other_users_rows_even_without_a_filter(client):
    a, ds_a = await user_with_data(client)
    b, _ = await user_with_data(client)
    await run_sql(client, a, "SELECT 'a-secret'", ds_a)
    b_id = (await client.get("/api/auth/me", headers=b)).json()["user"]["id"]
    a_id = (await client.get("/api/auth/me", headers=a)).json()["user"]["id"]
    async with audit.user_history_session(b_id) as s:
        seen = [r.user_id for r in (await s.execute(select(AuditLog))).scalars()]  # deliberately unfiltered
    assert seen and set(seen) == {b_id}
    async with audit.user_history_session(b_id) as s:
        assert (await s.execute(select(AuditLog).where(AuditLog.user_id == a_id))).first() is None


async def test_user_cannot_see_diff_or_undo_other_users_changes(client):
    a, ds_a = await user_with_data(client)
    b, _ = await user_with_data(client)
    p, _ = await do_write(client, a, ds_a, "DELETE FROM employees WHERE id = 1")
    entry = (await history(client, a, action_type="execute", status="executed"))[0]
    assert not any(i["id"] == entry["id"] for i in await history(client, b))
    assert (await client.get(f"/api/history/{entry['id']}/diff", headers=b)).status_code == 404
    assert (await client.post(f"/api/sql/changes/{p['change_request_id']}/undo", headers=b)).status_code == 404
    assert (await client.get("/api/admin/history", headers=b)).status_code == 403


async def test_diff_shows_removed_and_changed_rows(client):
    h, ds = await user_with_data(client)
    await do_write(client, h, ds, "UPDATE employees SET salary = 999 WHERE id = 2")
    entry = (await history(client, h, action_type="execute", status="executed"))[0]
    d = (await client.get(f"/api/history/{entry['id']}/diff", headers=h)).json()
    assert d["available"] and d["removed"]["rows"] == [[2, "bob", 200]] and d["added"]["rows"] == [[2, "bob", 999]]


async def test_filters(client):
    h, ds = await user_with_data(client)
    await run_sql(client, h, "SELECT 1", ds)
    await do_write(client, h, ds, "DELETE FROM employees WHERE id = 3")
    assert all(i["statement_class"] == "WRITE" for i in await history(client, h, statement_class="WRITE"))
    assert all("employees" in (i["target_table"] or "") for i in await history(client, h, table="employees"))
    assert await history(client, h, date_from="2999-01-01T00:00:00Z") == []


async def test_admin_sees_everyone_and_exports_csv(client):
    a, ds_a = await user_with_data(client)
    await run_sql(client, a, "SELECT 'from-a'", ds_a)
    admin = await register(client)
    await make_admin(client, admin)
    r = await client.get("/api/admin/history", headers=admin, params={"limit": 500})
    assert r.status_code == 200 and len({i["user_id"] for i in r.json()["items"]}) >= 2
    r = await client.get("/api/admin/history/export.csv", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert rows and "final_sql_executed" in rows[0] and "email" in rows[0]


async def test_admin_export_filters_by_email_and_defuses_formulas(client):
    import uuid

    email = f"formula-{uuid.uuid4().hex[:8]}@test.io"
    a = await register(client, email)
    ds = await upload_csv(client, a)
    await ask(client, a, ds, '=HYPERLINK("http://x") what is the average salary?')
    admin = await register(client)
    await make_admin(client, admin)
    listed = (await client.get("/api/admin/history", headers=admin, params={"email": email})).json()
    r = await client.get("/api/admin/history/export.csv", headers=admin, params={"email": email})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == listed["total"] > 0 and {row["email"] for row in rows} == {email}
    questions = [row["original_nl_request"] for row in rows if row["action_type"] == "nl_query"]
    assert questions == ["'=HYPERLINK(\"http://x\") what is the average salary?"]
