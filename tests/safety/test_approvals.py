"""Phase 9: access levels and approvals (D38)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from backend.safety.classifier import classify
from backend.safety.policy import approval_reasons, decide
from tests.conftest import admin_session, make_admin, register, rows_of, upload_csv

pytestmark = pytest.mark.approvals


async def me(client, h) -> dict:
    return (await client.get("/api/auth/me", headers=h)).json()["user"]


async def set_role(client, h, role: str) -> None:
    from backend.db.database import AsyncSessionLocal

    uid = (await me(client, h))["id"]
    async with AsyncSessionLocal() as s:
        await s.execute(text("UPDATE users SET role = :r WHERE id = :id"), {"r": role, "id": uid})
        await s.commit()


async def preview(client, h, sql, ds=None):
    r = await client.post("/api/sql/preview", headers=h, json={"sql": sql, "datasource_id": ds})
    assert r.status_code == 200, r.text
    return r.json()


async def confirm(client, h, cr, phrase=None):
    return await client.post(f"/api/sql/changes/{cr}/confirm", headers=h, json={"confirm": True, "confirm_phrase": phrase})


async def setup(client):
    """An editor with the employees table, and an approver."""
    editor = await register(client)
    ds = await upload_csv(client, editor)
    approver = await register(client)
    await set_role(client, approver, "approver")
    return editor, ds, approver


async def audit_of(cr_id: str) -> list[tuple]:
    async with admin_session() as s:
        return (await s.execute(text("""SELECT u.role, a.action_type, a.status FROM audit_log a JOIN users u ON u.id = a.user_id
                                        WHERE a.change_request_id = :c ORDER BY a.timestamp"""), {"c": cr_id})).all()


# ---------------------------------------------------------------- policy

def test_role_matrix():
    write, danger = classify("DELETE FROM t WHERE a = 1"), classify("DELETE FROM t")
    assert decide(write, "viewer").allowed is False and decide(classify("SELECT 1"), "viewer").allowed
    assert decide(write, "editor").allowed and decide(danger, "editor").allowed
    assert decide(classify("DROP TABLE t"), "approver").allowed is False  # still admin-only
    assert approval_reasons("WRITE", "editor", [{"name": "a"}], set()) == []
    assert approval_reasons("DANGEROUS", "editor", [], set()) == ["DANGEROUS changes need an approver"]
    assert approval_reasons("DANGEROUS", "approver", [], set()) == ["DANGEROUS changes need an approver"]
    assert approval_reasons("DANGEROUS", "admin", [{"name": "salary"}], {"salary"}) == []
    assert approval_reasons("WRITE", "editor", [{"name": "salary"}, {"name": "name"}], {"salary", "id"}) == [
        "Changes protected column salary"]


# ---------------------------------------------------------------- the flow

async def test_dangerous_change_waits_and_runs_as_the_requester_once_approved(client):
    editor, ds, approver = await setup(client)
    p = await preview(client, editor, "DELETE FROM employees", ds)
    assert p["approval_required"] is True and p["approval_reasons"] == ["DANGEROUS changes need an approver"]

    r = await confirm(client, editor, p["change_request_id"], "employees")
    assert r.status_code == 200 and r.json()["status"] == "pending_approval" and r.json()["approval_status"] == "pending"
    assert len(await rows_of(client, editor, "SELECT * FROM employees")) == 3  # nothing ran yet

    assert (await client.get("/api/approvals/count", headers=approver)).json()["pending"] >= 1
    pending = (await client.get("/api/approvals", headers=approver)).json()
    item = next(x for x in pending if x["id"] == p["change_request_id"])
    assert item["requester_email"] == (await me(client, editor))["email"]
    assert [c["name"] for c in item["preview"]["columns"]] == ["id", "name", "salary"]

    r = await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=approver, json={"note": "ok, cleanup"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "executed" and out["approval_status"] == "approved" and out["rows_affected"] == 3
    assert out["approver_email"] == (await me(client, approver))["email"] and out["approval_note"] == "ok, cleanup"
    assert await rows_of(client, editor, "SELECT * FROM employees") == []

    seen = (await client.get(f"/api/sql/changes/{p['change_request_id']}", headers=editor)).json()
    assert seen["status"] == "executed" and seen["approval_note"] == "ok, cleanup"
    assert await audit_of(p["change_request_id"]) == [
        ("editor", "preview", "previewed"), ("editor", "request_approval", "pending"),
        ("approver", "approve", "approved"), ("editor", "approve", "approved"), ("editor", "execute", "executed")]
    # the requester can still undo it
    r = await client.post(f"/api/sql/changes/{p['change_request_id']}/undo", headers=editor)
    assert r.status_code == 200 and len(await rows_of(client, editor, "SELECT * FROM employees")) == 3


async def test_ordinary_writes_need_no_approval(client):
    editor, ds, _ = await setup(client)
    p = await preview(client, editor, "UPDATE employees SET name = 'x' WHERE id = 1", ds)
    assert p["approval_required"] is False
    assert (await confirm(client, editor, p["change_request_id"])).json()["status"] == "executed"


async def test_nobody_approves_their_own_change(client):
    editor, ds, approver = await setup(client)
    await set_role(client, editor, "approver")  # an approver's own change still needs someone else
    p = await preview(client, editor, "DELETE FROM employees", ds)
    await confirm(client, editor, p["change_request_id"], "employees")
    r = await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=editor, json={})
    assert r.status_code == 403 and "own change" in r.json()["detail"]
    assert all(x["id"] != p["change_request_id"] for x in (await client.get("/api/approvals", headers=editor)).json())
    r = await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=approver, json={})
    assert r.status_code == 200 and r.json()["status"] == "executed"


async def test_editors_cannot_approve(client):
    editor, ds, _ = await setup(client)
    other = await register(client)
    p = await preview(client, editor, "DELETE FROM employees", ds)
    await confirm(client, editor, p["change_request_id"], "employees")
    assert (await client.get("/api/approvals", headers=other)).status_code == 403
    assert (await client.get("/api/approvals/count", headers=other)).json() == {"pending": 0}
    assert (await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=other, json={})).status_code == 403
    assert (await client.get(f"/api/approvals/{p['change_request_id']}", headers=other)).status_code == 404


async def test_rejection_needs_a_note_and_changes_nothing(client):
    editor, ds, approver = await setup(client)
    p = await preview(client, editor, "DELETE FROM employees", ds)
    await confirm(client, editor, p["change_request_id"], "employees")
    url = f"/api/approvals/{p['change_request_id']}/reject"
    assert (await client.post(url, headers=approver, json={})).status_code == 400
    r = await client.post(url, headers=approver, json={"note": "Too broad: add a WHERE"})
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["approval_note"] == "Too broad: add a WHERE"
    assert len(await rows_of(client, editor, "SELECT * FROM employees")) == 3
    assert (await confirm(client, editor, p["change_request_id"], "employees")).status_code == 409
    mine = (await client.get("/api/approvals", headers=editor, params={"scope": "mine"})).json()
    assert [(x["id"], x["approval_status"]) for x in mine] == [(p["change_request_id"], "rejected")]


async def test_requester_can_withdraw(client):
    editor, ds, approver = await setup(client)
    p = await preview(client, editor, "DELETE FROM employees", ds)
    await confirm(client, editor, p["change_request_id"], "employees")
    r = await client.post(f"/api/sql/changes/{p['change_request_id']}/reject", headers=editor)
    assert r.json()["status"] == "rejected" and r.json()["approval_status"] == "withdrawn"
    assert (await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=approver, json={})).status_code == 409


async def test_protected_column_change_waits_and_goes_stale_if_the_data_moves(client):
    editor, ds, approver = await setup(client)
    admin = await register(client)
    await make_admin(client, admin)
    uid = (await me(client, editor))["id"]
    r = await client.post("/api/admin/protected-columns", headers=admin,
                          json={"owner_user_id": uid, "table": "employees", "column": "salary"})
    assert r.status_code == 201, r.text
    schema = (await client.get(f"/api/datasources/{ds}/schema", headers=editor)).json()
    assert {c["name"]: c["protected"] for c in schema["tables"][0]["columns"]} == {"id": False, "name": False, "salary": True}

    p = await preview(client, editor, "UPDATE employees SET name = 'x' WHERE id = 1", ds)
    assert p["approval_required"] is False  # salary untouched
    p = await preview(client, editor, "UPDATE employees SET salary = salary + 1 WHERE salary > 150", ds)
    assert p["approval_reasons"] == ["Changes protected column salary"] and p["affected_rows"] == 2
    await confirm(client, editor, p["change_request_id"])

    async with admin_session() as s:  # someone else's change to the same rows meanwhile
        schema_name = (await s.execute(text("SELECT schema_name FROM users WHERE id = :u"), {"u": uid})).scalar()
        await s.execute(text(f'INSERT INTO "{schema_name}".employees VALUES (4, \'dee\', 400)'))
        await s.commit()
    r = await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=approver, json={})
    assert r.status_code == 409 and "3 rows would now be affected instead of 2" in r.json()["detail"]
    seen = (await client.get(f"/api/sql/changes/{p['change_request_id']}", headers=editor)).json()
    assert seen["status"] == "stale" and sorted(x[0] for x in await rows_of(client, editor, "SELECT salary FROM employees")) == [100, 200, 300, 400]


async def test_reupload_of_a_table_with_protected_columns_waits(client):
    editor, ds, approver = await setup(client)
    admin = await register(client)
    await make_admin(client, admin)
    uid = (await me(client, editor))["id"]
    await client.post("/api/admin/protected-columns", headers=admin, json={"owner_user_id": uid, "table": "employees", "column": "salary"})
    r = await client.post(f"/api/datasources/{ds}/reupload", headers=editor,
                          files={"file": ("e.csv", b"id,name,salary\n1,ann,100\n", "text/csv")})
    cr = r.json()["change_request"]
    assert cr["approval_status"] == "required" and cr["approval_reasons"] == ["Changes protected column salary"]
    assert (await confirm(client, editor, cr["id"])).json()["status"] == "pending_approval"
    r = await client.post(f"/api/approvals/{cr['id']}/approve", headers=approver, json={})
    assert r.status_code == 200 and r.json()["status"] == "executed"
    assert await rows_of(client, editor, "SELECT count(*) FROM employees") == [[1]]


async def test_pending_requests_expire(client):
    editor, ds, approver = await setup(client)
    p = await preview(client, editor, "DELETE FROM employees", ds)
    await confirm(client, editor, p["change_request_id"], "employees")
    async with admin_session() as s:
        await s.execute(text("UPDATE change_requests SET expires_at = :t WHERE id = :c"),
                        {"t": datetime.now(timezone.utc) - timedelta(minutes=1), "c": p["change_request_id"]})
        await s.commit()
    assert (await client.post(f"/api/approvals/{p['change_request_id']}/approve", headers=approver, json={})).status_code == 410
    assert (await client.get(f"/api/sql/changes/{p['change_request_id']}", headers=editor)).json()["status"] == "expired"


async def test_admins_never_wait(client):
    admin = await register(client)
    await make_admin(client, admin)
    ds = await upload_csv(client, admin)
    p = await preview(client, admin, "DELETE FROM employees", ds)
    assert p["approval_required"] is False
    assert (await confirm(client, admin, p["change_request_id"], "employees")).json()["status"] == "executed"


# ---------------------------------------------------------------- viewers and admin endpoints

async def test_viewers_only_read(client):
    viewer = await register(client)
    ds = await upload_csv(client, viewer)
    await set_role(client, viewer, "viewer")
    assert len(await rows_of(client, viewer, "SELECT * FROM employees")) == 3
    r = await client.post("/api/sql/preview", headers=viewer, json={"sql": "DELETE FROM employees WHERE id = 1", "datasource_id": ds})
    assert r.status_code == 403 and "viewer" in r.json()["detail"]
    r = await client.post("/api/datasources/upload", headers=viewer, files={"file": ("x.csv", b"a\n1\n", "text/csv")}, data={"name": "x"})
    assert r.status_code == 403
    r = await client.post(f"/api/datasources/{ds}/reupload", headers=viewer, files={"file": ("x.csv", b"a\n1\n", "text/csv")})
    assert r.status_code == 403


async def test_admin_user_and_protection_endpoints(client):
    admin = await register(client)
    await make_admin(client, admin)
    editor = await register(client)
    await upload_csv(client, editor)
    uid = (await me(client, editor))["id"]
    assert (await client.get("/api/admin/users", headers=editor)).status_code == 403
    users = (await client.get("/api/admin/users", headers=admin)).json()
    assert next(u for u in users if u["id"] == uid)["datasource_count"] == 1

    assert (await client.patch(f"/api/admin/users/{uid}", headers=admin, json={"role": "boss"})).status_code == 422
    r = await client.patch(f"/api/admin/users/{uid}", headers=admin, json={"role": "approver"})
    assert r.status_code == 200 and (await me(client, editor))["role"] == "approver"
    own = (await me(client, admin))["id"]
    assert (await client.patch(f"/api/admin/users/{own}", headers=admin, json={"role": "editor"})).status_code == 400

    body = {"owner_user_id": uid, "table": "employees", "column": "salary"}
    assert (await client.post("/api/admin/protected-columns", headers=editor, json=body)).status_code == 403
    assert (await client.post("/api/admin/protected-columns", headers=admin, json=body | {"column": "nope"})).status_code == 404
    pid = (await client.post("/api/admin/protected-columns", headers=admin, json=body)).json()["id"]
    assert (await client.post("/api/admin/protected-columns", headers=admin, json=body)).status_code == 409
    tables = (await client.get(f"/api/admin/users/{uid}/tables", headers=admin)).json()
    assert tables == [{"table": "employees", "columns": [
        {"name": "id", "type": "bigint", "protected_id": None}, {"name": "name", "type": "text", "protected_id": None},
        {"name": "salary", "type": "bigint", "protected_id": pid}]}]
    assert (await client.delete(f"/api/admin/protected-columns/{pid}", headers=admin)).status_code == 200
    assert (await client.get(f"/api/admin/users/{uid}/tables", headers=admin)).json()[0]["columns"][2]["protected_id"] is None
