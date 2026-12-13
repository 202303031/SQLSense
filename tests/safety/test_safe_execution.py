"""Phase 2: writes need preview + confirmation, run transactionally, and can be undone."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from backend.db.database import AsyncSessionLocal
from tests.conftest import make_admin, register, rows_of, run_sql, upload_csv

CSV = b"id,name,salary\n1,ann,100\n2,bob,200\n3,cy,300\n4,dee,400\n"


async def setup(client, admin=False):
    h = await register(client)
    if admin:
        await make_admin(client, h)
    ds = await upload_csv(client, h, body=CSV)
    return h, ds


async def preview(client, h, sql, ds=None):
    return await client.post("/api/sql/preview", headers=h, json={"sql": sql, "datasource_id": ds})


async def confirm(client, h, cr, phrase=None, ok=True):
    return await client.post(f"/api/sql/changes/{cr}/confirm", headers=h, json={"confirm": ok, "confirm_phrase": phrase})


async def test_reads_run_directly_with_row_limit(client):
    h, _ = await setup(client)
    r = await run_sql(client, h, "SELECT * FROM employees ORDER BY id")
    body = r.json()
    assert r.status_code == 200 and body["row_count"] == 4 and body["truncated"] is False


async def test_writes_cannot_run_without_preview(client):
    h, _ = await setup(client)
    for sql in ["DELETE FROM employees WHERE id = 1", "DELETE FROM employees", "DROP TABLE employees",
                "WITH d AS (DELETE FROM employees RETURNING *) SELECT * FROM d"]:
        assert (await run_sql(client, h, sql)).status_code == 400, sql
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 4


async def test_preview_counts_rows_and_changes_nothing(client):
    h, ds = await setup(client)
    p = (await preview(client, h, "DELETE FROM employees WHERE salary > 150", ds)).json()
    assert p["statement_class"] == "WRITE" and p["affected_rows"] == 3 and p["confirmation"] == "confirm"
    assert len(p["sample_before"]["rows"]) == 3 and p["undo_available"] is True
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 4  # dry run rolled back


async def test_confirm_requires_explicit_true(client):
    h, ds = await setup(client)
    cr = (await preview(client, h, "DELETE FROM employees WHERE id = 1", ds)).json()["change_request_id"]
    assert (await confirm(client, h, cr, ok=False)).status_code == 400
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 4


async def test_confirmed_write_then_undo_restores_exact_data(client):
    h, ds = await setup(client)
    before = await rows_of(client, h, "SELECT * FROM employees ORDER BY id")
    cr = (await preview(client, h, "UPDATE employees SET salary = salary * 10 WHERE id <= 2", ds)).json()["change_request_id"]
    done = (await confirm(client, h, cr)).json()
    assert done["status"] == "executed" and done["rows_affected"] == 2
    assert [r[2] for r in await rows_of(client, h, "SELECT * FROM employees ORDER BY id")] == [1000, 2000, 300, 400]

    undone = await client.post(f"/api/sql/changes/{cr}/undo", headers=h)
    assert undone.status_code == 200 and undone.json()["status"] == "undone"
    assert await rows_of(client, h, "SELECT * FROM employees ORDER BY id") == before

    vs = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()
    assert [(v["version"], v["action"]) for v in vs] == [(3, "undo"), (2, "write"), (1, "upload")]
    assert (await client.post(f"/api/sql/changes/{cr}/undo", headers=h)).status_code == 409  # only once


async def test_delete_without_where_needs_table_name(client):
    h, ds = await setup(client)
    p = (await preview(client, h, "DELETE FROM employees", ds)).json()
    assert p["statement_class"] == "DANGEROUS" and p["confirmation"] == "type_table_name" and p["affected_rows"] == 4
    assert (await confirm(client, h, p["change_request_id"])).status_code == 400
    assert (await confirm(client, h, p["change_request_id"], phrase="nope")).status_code == 400
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 4
    assert (await confirm(client, h, p["change_request_id"], phrase="employees")).status_code == 200
    assert await rows_of(client, h, "SELECT * FROM employees") == []


async def test_where_matching_every_row_is_escalated(client):
    h, ds = await setup(client)
    p = (await preview(client, h, "DELETE FROM employees WHERE salary > 0", ds)).json()
    assert p["statement_class"] == "DANGEROUS" and p["confirmation"] == "type_table_name"


async def test_drop_is_admin_only_and_undoable(client):
    h, ds = await setup(client)
    assert (await preview(client, h, "DROP TABLE employees", ds)).status_code == 403

    a, ads = await setup(client, admin=True)
    p = (await preview(client, a, "DROP TABLE employees", ads)).json()
    assert p["affected_rows"] == 4
    assert (await confirm(client, a, p["change_request_id"], phrase="employees")).status_code == 200
    assert (await run_sql(client, a, "SELECT * FROM employees")).status_code == 400  # gone
    assert (await client.post(f"/api/sql/changes/{p['change_request_id']}/undo", headers=a)).status_code == 200
    assert len(await rows_of(client, a, "SELECT * FROM employees")) == 4


async def test_alter_and_undo_restores_structure(client):
    a, ds = await setup(client, admin=True)
    p = (await preview(client, a, "ALTER TABLE employees DROP COLUMN salary", ds)).json()
    await confirm(client, a, p["change_request_id"], phrase="employees")
    assert (await run_sql(client, a, "SELECT salary FROM employees")).status_code == 400
    await client.post(f"/api/sql/changes/{p['change_request_id']}/undo", headers=a)
    assert sorted(r[0] for r in await rows_of(client, a, "SELECT salary FROM employees")) == [100, 200, 300, 400]


async def test_index_create_and_undo(client):
    a, ds = await setup(client, admin=True)
    p = (await preview(client, a, "CREATE INDEX idx_emp_salary ON employees (salary)", ds)).json()
    assert p["statement_class"] == "DDL"
    await confirm(client, a, p["change_request_id"])

    async def has_index():
        async with AsyncSessionLocal() as s:
            return bool((await s.execute(text("SELECT 1 FROM pg_indexes WHERE indexname = 'idx_emp_salary'"))).first())

    assert await has_index()
    assert (await client.post(f"/api/sql/changes/{p['change_request_id']}/undo", headers=a)).status_code == 200
    assert not await has_index()


async def test_create_table_undo_drops_it(client):
    a, ds = await setup(client, admin=True)
    p = (await preview(client, a, "CREATE TABLE rich AS SELECT * FROM employees WHERE salary > 250", ds)).json()
    await confirm(client, a, p["change_request_id"])
    assert len(await rows_of(client, a, "SELECT * FROM rich")) == 2
    schema = (await client.get(f"/api/datasources/{ds}/schema", headers=a)).json()
    assert "rich" in [t["name"] for t in schema["tables"]]  # the agent can now see it
    await client.post(f"/api/sql/changes/{p['change_request_id']}/undo", headers=a)
    assert (await run_sql(client, a, "SELECT * FROM rich")).status_code == 400


async def test_failed_write_rolls_back(client):
    h, ds = await setup(client)
    # Passes the dry run, then the data changes underneath it so the real run fails.
    p = (await preview(client, h, "UPDATE employees SET salary = salary / (id - 1) WHERE name = 'bob'", ds)).json()
    async with AsyncSessionLocal() as s:
        sch = (await s.execute(text("SELECT schema_name FROM users u JOIN datasources d ON d.user_id = u.id WHERE d.id = :d"), {"d": ds})).scalar()
        await s.execute(text(f"UPDATE {sch}.employees SET id = 1 WHERE name = 'bob'"))
        await s.commit()
    r = await confirm(client, h, p["change_request_id"])
    assert r.status_code == 400 and "rolled back" in r.json()["detail"]
    assert (await client.get(f"/api/sql/changes/{p['change_request_id']}", headers=h)).json()["status"] == "failed"
    vs = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()
    assert [v["version"] for v in vs] == [1] and vs[0]["snapshot_stored"] is False  # snapshot rolled back too
    assert [r[0] for r in await rows_of(client, h, "SELECT salary FROM employees WHERE name = 'bob'")] == [200]


async def test_only_newest_change_can_be_undone(client):
    h, ds = await setup(client)
    c1 = (await preview(client, h, "DELETE FROM employees WHERE id = 1", ds)).json()["change_request_id"]
    await confirm(client, h, c1)
    c2 = (await preview(client, h, "DELETE FROM employees WHERE id = 2", ds)).json()["change_request_id"]
    await confirm(client, h, c2)
    assert (await client.post(f"/api/sql/changes/{c1}/undo", headers=h)).status_code == 409
    assert (await client.post(f"/api/sql/changes/{c2}/undo", headers=h)).status_code == 200
    assert (await client.post(f"/api/sql/changes/{c1}/undo", headers=h)).status_code == 200
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 4


async def test_expired_preview_cannot_execute(client):
    h, ds = await setup(client)
    cr = (await preview(client, h, "DELETE FROM employees WHERE id = 1", ds)).json()["change_request_id"]
    async with AsyncSessionLocal() as s:
        await s.execute(text("UPDATE change_requests SET expires_at = :t WHERE id = :id"),
                        {"t": datetime.now(timezone.utc) - timedelta(minutes=1), "id": cr})
        await s.commit()
    assert (await confirm(client, h, cr)).status_code == 410
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 4


async def test_other_user_cannot_confirm_or_undo(client):
    a, ds = await setup(client)
    b, _ = await setup(client)
    cr = (await preview(client, a, "DELETE FROM employees WHERE id = 1", ds)).json()["change_request_id"]
    assert (await confirm(client, b, cr)).status_code == 404
    assert (await client.get(f"/api/sql/changes/{cr}", headers=b)).status_code == 404
    await confirm(client, a, cr)
    assert (await client.post(f"/api/sql/changes/{cr}/undo", headers=b)).status_code == 404
    # B previewing against A's datasource is refused too.
    assert (await preview(client, b, "DELETE FROM employees WHERE id = 2", ds)).status_code == 404


async def test_special_characters_in_user_sql(client):
    h, _ = await setup(client)
    assert await rows_of(client, h, "SELECT name FROM employees WHERE name LIKE 'a%'") == [["ann"]]
    assert await rows_of(client, h, "SELECT ':x' AS v, '5'::int AS n") == [[":x", 5]]
