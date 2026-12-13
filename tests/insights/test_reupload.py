"""Phase 4: profiles, re-upload with a change report, query re-validation, saved queries."""
from sqlalchemy import text

from backend.db.database import AsyncSessionLocal
from tests.conftest import admin_session, make_admin, register, rows_of, run_sql, upload_csv

CSV = b"id,name,salary\n1,ann,100\n2,bob,200\n3,cy,300\n4,dee,400\n"


async def setup(client, body=CSV):
    h = await register(client)
    ds = await upload_csv(client, h, body=body)
    return h, ds


async def reupload(client, h, ds, body, table=None):
    data = {"table": table} if table else {}
    return await client.post(f"/api/datasources/{ds}/reupload", headers=h, data=data,
                             files={"file": ("employees_v2.csv", body, "text/csv")})


async def confirm(client, h, cr, phrase=None):
    return await client.post(f"/api/sql/changes/{cr}/confirm", headers=h, json={"confirm": True, "confirm_phrase": phrase})


async def save(client, h, ds, name, sql):
    r = await client.post("/api/saved-queries", headers=h, json={"name": name, "sql": sql, "datasource_id": ds})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def staged_tables() -> set[str]:
    async with AsyncSessionLocal() as s:
        return set((await s.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'sqlsense_snapshots' AND tablename LIKE 'stage_%'"
        ))).scalars())


async def test_upload_records_profile_and_quality(client):
    h, ds = await setup(client)
    v = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()[0]
    assert v["quality_score"] == 100
    report = (await client.get(f"/api/versions/{v['id']}/report", headers=h)).json()
    assert report["profile"]["columns"]["salary"] == {
        "type": "bigint", "null_rate": 0.0, "distinct": 4, "unique": True, "min": 100.0, "max": 400.0, "mean": 250.0}
    assert report["version"]["action"] == "upload"


async def test_reupload_reports_data_changes_and_is_undoable(client):
    h, ds = await setup(client)
    before = await rows_of(client, h, "SELECT * FROM employees ORDER BY id")
    total = await save(client, h, ds, "payroll", "SELECT sum(salary) AS total FROM employees")
    names = await save(client, h, ds, "names", "SELECT name FROM employees WHERE id <= 2")
    await run_sql(client, h, "SELECT count(*) FROM employees", ds)  # a recent query, from the audit log

    body = b"id,name,salary\n1,ann,100\n2,bob,200\n3,,300\n4,dee,400\n5,eve,9000\n5,eve,9000\n"
    r = await reupload(client, h, ds, body)
    assert r.status_code == 200, r.text
    out = r.json()
    rep, cr = out["report"], out["change_request"]
    assert out["confirmation"] == "confirm" and cr["kind"] == "replace_table" and cr["status"] == "previewed"
    assert rep["row_count"] == {"before": 4, "after": 6}
    kinds = {(f["kind"], f.get("column")) for f in rep["findings"]}
    assert {("row_count", None), ("new_duplicates", None), ("null_rate_jump", "name"),
            ("lost_uniqueness", "id"), ("out_of_range", "salary")} <= kinds
    assert "Rows went from 4 to 6 (+50.0%)." in rep["summary"]
    assert rep["quality"]["after"] < rep["quality"]["before"] == 100
    by_name = {q["name"]: q for q in rep["queries"]}
    assert by_name["payroll"]["status"] == "changed" and by_name["names"]["status"] == "unchanged"
    recent = [q for q in rep["queries"] if q["source"] == "recent"]
    assert [(q["sql"], q["status"]) for q in recent] == [  # newest first; both also ran above
        ("SELECT COUNT(*) FROM employees", "changed"), ("SELECT * FROM employees ORDER BY id", "changed")]
    assert by_name["payroll"]["before"]["rows"] == 1

    # Nothing changed yet; the staged copy is not readable by the user.
    assert await rows_of(client, h, "SELECT * FROM employees ORDER BY id") == before
    assert (await run_sql(client, h, f"SELECT * FROM sqlsense_snapshots.{cr['preview']['staged_table']}")).status_code == 400

    # The dedupe recommendation is a write that goes through preview like any other.
    dedupe = next(x for x in rep["recommendations"] if x["action"] and x["action"]["type"] == "sql_preview")
    inspect = [x["action"]["sql"] for x in rep["recommendations"] if x["action"] and x["action"]["type"] == "inspect"]

    done = await confirm(client, h, cr["id"])
    assert done.status_code == 200 and done.json()["status"] == "executed", done.text
    assert len(await rows_of(client, h, "SELECT * FROM employees")) == 6
    assert cr["preview"]["staged_table"] not in await staged_tables()
    for sql in inspect:
        assert (await run_sql(client, h, sql)).status_code == 200, sql
    p = await client.post("/api/sql/preview", headers=h, json={"sql": dedupe["action"]["sql"], "datasource_id": ds})
    assert p.status_code == 200 and p.json()["affected_rows"] == 1, p.text

    vs = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()
    assert [(v["version"], v["action"]) for v in vs] == [(2, "reupload"), (1, "upload")]
    hist = (await client.get("/api/history?action_type=execute&status=executed", headers=h)).json()["items"]
    assert hist[0]["change_request_id"] == cr["id"] and hist[0]["undo_available"] is True

    # The report for the new version persists saved-query statuses (it is the live version).
    await client.get(f"/api/versions/{vs[0]['id']}/report", headers=h)
    assert (await client.get(f"/api/saved-queries/{total}", headers=h)).json()["last_status"] == "changed"
    assert (await client.get(f"/api/saved-queries/{names}", headers=h)).json()["last_status"] == "ok"

    assert (await client.post(f"/api/sql/changes/{cr['id']}/undo", headers=h)).status_code == 200
    assert await rows_of(client, h, "SELECT * FROM employees ORDER BY id") == before


async def test_renamed_column_breaks_saved_query_and_offers_fix(client):
    h, ds = await setup(client)
    sq = await save(client, h, ds, "top earners", "SELECT name, salary FROM employees WHERE salary >= 300 ORDER BY salary")
    body = b"id,name,base_salary\n1,ann,100\n2,bob,200\n3,cy,300\n4,dee,400\n"
    out = (await reupload(client, h, ds, body)).json()
    rep, cr = out["report"], out["change_request"]
    assert [(r["from"], r["to"]) for r in rep["schema"]["renamed"]] == [("salary", "base_salary")]
    q = rep["queries"][0]
    assert q["status"] == "broken" and "salary" in q["error"]
    assert q["fix"]["sql"] == "SELECT name, base_salary AS salary FROM employees WHERE base_salary >= 300 ORDER BY base_salary"
    assert q["after"] == q["before"]  # the fixed query returns exactly what the old one did
    fix = next(x["action"] for x in rep["recommendations"] if x["action"] and x["action"]["type"] == "fix_saved_query")
    assert fix["saved_query_id"] == sq

    # A breaking change needs the table name typed.
    assert out["confirmation"] == "type_table_name" and cr["statement_class"] == "DANGEROUS"
    assert (await confirm(client, h, cr["id"])).status_code == 400
    assert (await confirm(client, h, cr["id"], "employees")).status_code == 200
    assert (await run_sql(client, h, "SELECT salary FROM employees")).status_code == 400

    v2 = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()[0]
    await client.get(f"/api/versions/{v2['id']}/report", headers=h)
    assert (await client.get(f"/api/saved-queries/{sq}", headers=h)).json()["last_status"] == "broken"
    r = await client.patch(f"/api/saved-queries/{sq}", headers=h, json={"sql": fix["sql"]})
    assert r.status_code == 200 and r.json()["last_status"] is None
    assert await rows_of(client, h, fix["sql"]) == [["cy", 300], ["dee", 400]]

    # Undo restores the old structure.
    assert (await client.post(f"/api/sql/changes/{cr['id']}/undo", headers=h)).status_code == 200
    assert sorted(r[0] for r in await rows_of(client, h, "SELECT salary FROM employees")) == [100, 200, 300, 400]


async def test_confirm_refused_if_table_changed_since_preview(client):
    h, ds = await setup(client)
    first = (await reupload(client, h, ds, CSV + b"5,eve,500\n")).json()["change_request"]["id"]
    second = (await reupload(client, h, ds, CSV + b"6,fay,600\n")).json()["change_request"]["id"]
    assert (await confirm(client, h, first)).status_code == 200
    assert (await confirm(client, h, second)).status_code == 409  # its report described the old data
    assert [r[0] for r in await rows_of(client, h, "SELECT name FROM employees WHERE id > 4")] == ["eve"]


async def test_reject_and_bad_uploads_leave_nothing_staged(client):
    h, ds = await setup(client)
    out = (await reupload(client, h, ds, CSV)).json()
    staged = out["change_request"]["preview"]["staged_table"]
    assert staged in await staged_tables()
    assert out["report"]["summary"] == "No changes to employees's columns, row count or data quality."
    assert (await client.post(f"/api/sql/changes/{out['change_request']['id']}/reject", headers=h)).status_code == 200
    assert staged not in await staged_tables()

    before = await staged_tables()
    assert (await reupload(client, h, ds, b"")).status_code == 400
    assert (await reupload(client, h, ds, CSV, table="nope")).status_code == 404
    assert await staged_tables() == before


async def test_reports_and_reuploads_are_private(client):
    a, ds = await setup(client)
    b, _ = await setup(client)
    v = (await client.get(f"/api/datasources/{ds}/versions", headers=a)).json()[0]
    assert (await client.get(f"/api/versions/{v['id']}/report", headers=b)).status_code == 404
    assert (await reupload(client, b, ds, CSV)).status_code == 404
    out = (await reupload(client, a, ds, CSV)).json()
    assert (await confirm(client, b, out["change_request"]["id"])).status_code == 404

    # The staged copy and the snapshots are readable by their owner's read-only role and nobody else's.
    async with admin_session() as s:
        stage = out["change_request"]["preview"]["staged_table"]
        grantees = set((await s.execute(text(
            "SELECT grantee FROM information_schema.role_table_grants WHERE table_schema = 'sqlsense_snapshots' "
            "AND table_name = :t AND privilege_type = 'SELECT'"), {"t": stage})).scalars())
        owner = (await s.execute(text(
            "SELECT schema_name FROM users u JOIN datasources d ON d.user_id = u.id WHERE d.id = :d"), {"d": ds})).scalar()
        b_id = (await client.get("/api/auth/me", headers=b)).json()["user"]["id"]
        other = (await s.execute(text("SELECT schema_name FROM users WHERE id = :u"), {"u": b_id})).scalar()
        b_grants = (await s.execute(text(
            "SELECT count(*) FROM information_schema.role_table_grants WHERE table_schema = 'sqlsense_snapshots' "
            "AND grantee = :r"), {"r": f"{other}_ro"})).scalar()
    assert f"{owner}_ro" in grantees and not any(g.startswith("u_") and g != f"{owner}_ro" for g in grantees)
    assert b_grants == 0


async def test_saved_query_crud_and_validation(client):
    h, ds = await setup(client)
    other, _ = await setup(client)
    bad = await client.post("/api/saved-queries", headers=h, json={"name": "x", "sql": "DELETE FROM employees"})
    assert bad.status_code == 400
    assert (await client.post("/api/saved-queries", headers=other,
                              json={"name": "x", "sql": "SELECT 1", "datasource_id": ds})).status_code == 404
    sq = await save(client, h, ds, "all", "select * from employees")
    got = (await client.get(f"/api/saved-queries/{sq}", headers=h)).json()
    assert got["sql"] == "SELECT * FROM employees" and "user_id" not in got
    assert [q["id"] for q in (await client.get("/api/saved-queries", headers=h)).json()] == [sq]
    assert (await client.get("/api/saved-queries", headers=other)).json() == []
    assert (await client.get(f"/api/saved-queries/{sq}", headers=other)).status_code == 404
    assert (await client.patch(f"/api/saved-queries/{sq}", headers=h, json={"sql": "DROP TABLE employees"})).status_code == 400
    assert (await client.patch(f"/api/saved-queries/{sq}", headers=h, json={"name": "renamed"})).json()["name"] == "renamed"
    assert (await client.delete(f"/api/saved-queries/{sq}", headers=other)).status_code == 404
    assert (await client.delete(f"/api/saved-queries/{sq}", headers=h)).status_code == 200
    assert (await client.get(f"/api/saved-queries/{sq}", headers=h)).status_code == 404


async def _upload_after_delete(client, h, first_ds, body):
    assert (await client.delete(f"/api/datasources/{first_ds}", headers=h)).status_code == 200
    ds = await upload_csv(client, h, body=body)  # same table name, `employees`, again
    vs = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()
    assert [v["table"] for v in vs] == ["employees"]
    report = (await client.get(f"/api/versions/{vs[0]['id']}/report", headers=h))
    assert report.status_code == 200, report.text
    return ds, vs[0], report.json()


async def test_upload_reuses_name_of_deleted_datasource(client):
    """Deleting a datasource keeps its version rows; an upload that gets the same table name
    used to write version 1 again (UniqueViolation, HTTP 500)."""
    h, ds = await setup(client)
    ds2, v, report = await _upload_after_delete(client, h, ds, b"code,label\n1,x\n2,y\n")
    assert v["version"] == 3 and v["action"] == "upload"  # 1 upload, 2 delete, 3 upload
    # The deleted table is not the "before" of the new one: the report describes a new table.
    assert report["row_count"]["before"] is None and report["row_count"]["after"] == 2
    assert {c["column"] for c in report["schema"]["added"]} == {"code", "label"}
    assert report["schema"]["removed"] == [] and report["schema"]["renamed"] == []
    assert await rows_of(client, h, "SELECT label FROM employees ORDER BY code") == [["x"], ["y"]]


async def test_upload_after_drop_then_delete(client):
    """The newest version is already a dropped one (DROP TABLE, then delete the datasource)."""
    h, ds = await setup(client)
    await make_admin(client, h)  # DROP TABLE is admin-only
    r = await client.post("/api/sql/preview", headers=h, json={"sql": "DROP TABLE employees", "datasource_id": ds})
    assert r.status_code == 200, r.text
    assert (await confirm(client, h, r.json()["change_request_id"], "employees")).status_code == 200
    _, v, report = await _upload_after_delete(client, h, ds, CSV)
    assert v["version"] == 3  # 1 upload, 2 ddl (dropped), 3 upload: no extra version for an absent table
    assert report["row_count"]["before"] is None and report["schema"]["removed"] == []
