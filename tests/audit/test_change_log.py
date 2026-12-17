"""Phase 10: each user's change log as a downloadable file (D39)."""
import csv
import io
from datetime import datetime, timezone

import pytest

from backend.audit import export
from backend.db.models import AuditLog
from tests.conftest import make_admin, register, run_sql, upload_csv


async def change(client, h, ds, sql, phrase=None):
    p = (await client.post("/api/sql/preview", headers=h, json={"sql": sql, "datasource_id": ds})).json()
    r = await client.post(f"/api/sql/changes/{p['change_request_id']}/confirm", headers=h,
                          json={"confirm": True, "confirm_phrase": phrase})
    assert r.status_code == 200, r.text
    return r.json()


async def log_of(client, h, fmt="log", **params) -> str:
    r = await client.get(f"/api/history/export.{fmt}", headers=h, params=params)
    assert r.status_code == 200, r.text
    assert "attachment; filename=sqlsense_log_" in r.headers["content-disposition"]
    return r.text


async def test_text_log_lists_changes_oldest_first_with_columns(client):
    h = await register(client, "logger@test.io")
    ds = await upload_csv(client, h)
    await run_sql(client, h, "SELECT * FROM employees", ds)  # a read: not a change
    cr = await change(client, h, ds, "UPDATE employees SET salary = salary + 1 WHERE id <= 2")
    await client.post(f"/api/sql/changes/{cr['id']}/undo", headers=h)

    text = await log_of(client, h)
    lines = text.splitlines()
    assert lines[0] == "# SQLSense change log for logger@test.io"
    entries = [ln for ln in lines if ln[:2] == "20"]
    actions = [ln.split()[1] for ln in entries]
    assert actions == ["UPLOAD", "PREVIEW", "EXECUTE", "EXECUTE", "UNDO"]
    assert "SQL_READ" not in text
    assert "    columns: salary: update 2 rows" in text
    assert "    sql: UPDATE employees SET salary = salary + 1 WHERE id <= 2" in text
    stamps = [ln.split()[0] for ln in entries]
    assert stamps == sorted(stamps) and all(s.endswith("Z") for s in stamps)
    assert "SQL_READ" in await log_of(client, h, kind="all")


async def test_csv_log(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    await change(client, h, ds, "DELETE FROM employees WHERE id = 3")
    rows = list(csv.DictReader(io.StringIO(await log_of(client, h, "csv"))))
    assert list(rows[0].keys()) == export.CSV_COLUMNS
    executed = next(r for r in rows if r["action"] == "execute" and r["status"] == "executed")
    assert executed["table"] == "employees" and executed["rows"] == "1"
    assert executed["columns"] == "id: delete 1 rows; name: delete 1 rows; salary: delete 1 rows"
    assert executed["sql"] == "DELETE FROM employees WHERE id = 3"


async def test_each_user_gets_only_their_own_log(client):
    a, b = await register(client), await register(client)
    ds = await upload_csv(client, a)
    await change(client, a, ds, "DELETE FROM employees WHERE id = 3")
    other = await log_of(client, b)
    assert "employees" not in other and "0 entries" in other


@pytest.mark.approvals
async def test_approver_and_note_are_in_the_log(client):
    from tests.safety.test_approvals import set_role

    editor = await register(client)
    ds = await upload_csv(client, editor)
    approver = await register(client, "boss-approver@test.io")
    await set_role(client, approver, "approver")
    cr = await change(client, editor, ds, "DELETE FROM employees", "employees")
    assert cr["status"] == "pending_approval"
    await client.post(f"/api/approvals/{cr['id']}/approve", headers=approver, json={"note": "agreed"})

    text = await log_of(client, editor)
    assert [ln.split()[1] for ln in text.splitlines() if ln[:2] == "20"][-4:] == [
        "PREVIEW", "REQUEST_APPROVAL", "APPROVE", "EXECUTE"]
    execute_line = next(ln for ln in text.splitlines() if ln[:2] == "20" and "EXECUTE" in ln and "executed" in ln)
    assert "approver=boss-approver@test.io" in execute_line
    assert "REQUEST_APPROVAL" in text and "    note: agreed" in text
    mine = await log_of(client, approver)
    assert "APPROVE" in mine and "approved" in mine


async def test_admin_downloads_any_users_log(client):
    admin, user = await register(client), await register(client, "someone@test.io")
    await make_admin(client, admin)
    ds = await upload_csv(client, user)
    await change(client, user, ds, "DELETE FROM employees WHERE id = 1")
    uid = (await client.get("/api/auth/me", headers=user)).json()["user"]["id"]
    assert (await client.get(f"/api/admin/users/{uid}/log.log", headers=user)).status_code == 403
    r = await client.get(f"/api/admin/users/{uid}/log.log", headers=admin)
    assert r.status_code == 200 and r.text.startswith("# SQLSense change log for someone@test.io")
    assert "DELETE FROM employees WHERE id = 1" in r.text
    assert (await client.get(f"/api/admin/users/{uid}/log.pdf", headers=admin)).status_code == 404
    assert (await client.get(f"/api/history/export.txt", headers=user)).status_code == 404


def test_formula_cells_are_neutralised():
    a = AuditLog(timestamp=datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc), action_type="upload", status="executed",
                 original_nl_request="=HYPERLINK(\"http://x\")", generated_sql="@SUM(1)")
    row = list(csv.reader(io.StringIO(export.to_csv([(a, "+me@x.io")], {}))))[1]
    assert row[0] == "2026-12-17T10:00:00Z"
    assert row[export.CSV_COLUMNS.index("question")] == "'=HYPERLINK(\"http://x\")"
    assert row[export.CSV_COLUMNS.index("sql")] == "'@SUM(1)" and row[export.CSV_COLUMNS.index("user")] == "'+me@x.io"
