"""Phase 11: edit sessions on working copies, ending in commit or rollback (D40)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from tests.conftest import admin_session, ask, make_admin, register, run_sql, upload_csv


async def start(client, h, ds):
    r = await client.post("/api/work-sessions", headers=h, json={"datasource_id": ds})
    assert r.status_code == 201, r.text
    return r.json()


async def current(client, h, ds):
    r = await client.get("/api/work-sessions/current", headers=h, params={"datasource_id": ds})
    assert r.status_code == 200, r.text
    return r.json()


async def change(client, h, ds, sql, phrase=None):
    r = await client.post("/api/sql/preview", headers=h, json={"sql": sql, "datasource_id": ds})
    assert r.status_code == 200, r.text
    p = r.json()
    r = await client.post(f"/api/sql/changes/{p['change_request_id']}/confirm", headers=h,
                          json={"confirm": True, "confirm_phrase": phrase})
    assert r.status_code == 200, r.text
    return p, r.json()


async def rows(client, h, sql, ds=None):
    r = await run_sql(client, h, sql, ds)
    assert r.status_code == 200, r.text
    return r.json()["rows"]


async def schema_of(client, h) -> str:
    uid = (await client.get("/api/auth/me", headers=h)).json()["user"]["id"]
    async with admin_session() as s:
        return (await s.execute(text("SELECT schema_name FROM users WHERE id = :u"), {"u": uid})).scalar()


async def copies(client, h) -> set[str]:
    schema = await schema_of(client, h)
    async with admin_session() as s:
        return set((await s.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = :s"),
                                    {"s": f"{schema}_work"})).scalars())


async def confirm(client, h, cr, phrase=None):
    r = await client.post(f"/api/sql/changes/{cr}/confirm", headers=h, json={"confirm": True, "confirm_phrase": phrase})
    assert r.status_code == 200, r.text
    return r.json()


async def test_changes_stay_in_the_copy_until_commit(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    assert ws["status"] == "active" and ws["tables"] == ["employees"] and await copies(client, h) == {"employees"}

    p, cr = await change(client, h, ds, "UPDATE employees SET salary = salary * 2 WHERE id <= 2")
    assert p["approval_required"] is False and p["undo_available"] is False
    assert any("working copy" in w for w in p["warnings"])
    assert p["columns"][0]["rows_changed"] == 2 and cr["status"] == "executed" and cr["rows_affected"] == 2

    in_session = await rows(client, h, "SELECT sum(salary) FROM employees", ds)
    original = await rows(client, h, "SELECT sum(salary) FROM employees")  # no datasource: the original
    assert in_session == [[900]] and original == [[600]]
    preview = (await client.get(f"/api/datasources/{ds}/preview", headers=h, params={"table": "employees"})).json()
    assert sorted(r[2] for r in preview["rows"]) == [200, 300, 400]  # the copy (the original has 100, 200, 300)

    ws = await current(client, h, ds)
    assert ws["statements"] == 1 and ws["columns_touched"] == {"employees": {"salary": "update"}} and ws["risky"] is False

    r = await client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["session"]["status"] == "committing" and len(out["changes"]) == 1
    c = out["changes"][0]
    assert c["change_request"]["sql"].startswith("-- commit edit session: replace table employees")
    assert c["report"]["row_count"] == {"before": 3, "after": 3}
    executed = await confirm(client, h, c["change_request"]["id"])
    assert executed["status"] == "executed"

    assert await current(client, h, ds) is None and await copies(client, h) == set()
    assert await rows(client, h, "SELECT sum(salary) FROM employees") == [[900]]
    v = (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json()[0]
    assert v["action"] == "reupload" and v["source"] == {"kind": "edit_session", "session": ws["id"]}
    # the committed change is one versioned replace: undoable as a whole
    r = await client.post(f"/api/sql/changes/{c['change_request']['id']}/undo", headers=h)
    assert r.status_code == 200 and await rows(client, h, "SELECT sum(salary) FROM employees") == [[600]]


async def test_rollback_drops_the_copies_and_changes_nothing(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    await change(client, h, ds, "DELETE FROM employees", "employees")
    assert await rows(client, h, "SELECT count(*) FROM employees", ds) == [[0]]
    r = await client.post(f"/api/work-sessions/{ws['id']}/rollback", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "rolled_back"
    assert await copies(client, h) == set() and await current(client, h, ds) is None
    assert await rows(client, h, "SELECT count(*) FROM employees", ds) == [[3]]
    assert (await client.post(f"/api/work-sessions/{ws['id']}/rollback", headers=h)).status_code == 409


async def test_commit_without_changes_just_ends_the_session(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    r = await client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h)
    assert r.json()["changes"] == [] and r.json()["session"]["status"] == "committed"
    assert await copies(client, h) == set()


async def test_the_agent_answers_from_the_copy(client, fake_llm):
    h = await register(client)
    ds = await upload_csv(client, h)
    await start(client, h, ds)
    await change(client, h, ds, "UPDATE employees SET salary = 1000 WHERE id = 1")
    events = await ask(client, h, ds, "average salary?")  # the fake LLM writes SELECT AVG(salary) ...
    answer = next(e for e in events if e["step"] == "answer" and e["status"] == "completed")["payload"]
    assert answer["rows"] == [[500.0]]  # (1000 + 200 + 300) / 3; the original says 200


async def test_one_session_per_datasource_and_no_reupload_meanwhile(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    await start(client, h, ds)
    r = await client.post("/api/work-sessions", headers=h, json={"datasource_id": ds})
    assert r.status_code == 409
    r = await client.post(f"/api/datasources/{ds}/reupload", headers=h, files={"file": ("e.csv", b"id\n1\n", "text/csv")})
    assert r.status_code == 409 and "edit session" in r.json()["detail"]
    other = await register(client)
    assert (await client.post("/api/work-sessions", headers=other, json={"datasource_id": ds})).status_code == 404


async def test_commit_refuses_when_the_original_changed_meanwhile(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    await change(client, h, ds, "UPDATE employees SET name = 'x' WHERE id = 1")
    await change(client, h, None, "UPDATE employees SET name = 'y' WHERE id = 2")  # outside the session
    r = await client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h)
    assert r.status_code == 409 and "changed outside the session" in r.json()["detail"]
    assert (await current(client, h, ds))["status"] == "active"


async def test_idle_sessions_roll_back(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    async with admin_session() as s:
        await s.execute(text("UPDATE work_sessions SET last_activity_at = :t WHERE id = :i"),
                        {"t": datetime.now(timezone.utc) - timedelta(hours=13), "i": ws["id"]})
        await s.commit()
    assert await current(client, h, ds) is None and await copies(client, h) == set()
    async with admin_session() as s:
        assert (await s.execute(text("SELECT status FROM work_sessions WHERE id = :i"), {"i": ws["id"]})).scalar() == "expired"


async def test_deleting_the_datasource_drops_the_copies(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    await start(client, h, ds)
    assert (await client.delete(f"/api/datasources/{ds}", headers=h)).status_code == 200
    assert await copies(client, h) == set()


async def test_viewers_cannot_start_sessions(client):
    from tests.safety.test_approvals import set_role

    h = await register(client)
    ds = await upload_csv(client, h)
    await set_role(client, h, "viewer")
    assert (await client.post("/api/work-sessions", headers=h, json={"datasource_id": ds})).status_code == 403


async def test_audit_trail_of_a_session(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    await change(client, h, ds, "DELETE FROM employees WHERE id = 1")
    await client.post(f"/api/work-sessions/{ws['id']}/rollback", headers=h)
    hist = (await client.get("/api/history", headers=h, params={"datasource_id": ds, "limit": 50})).json()["items"]
    actions = [e["action_type"] for e in reversed(hist)]
    assert actions[-5:] == ["session_start", "preview", "execute", "execute", "session_rollback"]


@pytest.mark.approvals
async def test_risky_session_commit_needs_an_approver(client):
    from tests.safety.test_approvals import set_role

    h = await register(client)
    ds = await upload_csv(client, h)
    approver = await register(client)
    await set_role(client, approver, "approver")
    ws = await start(client, h, ds)
    p, cr = await change(client, h, ds, "DELETE FROM employees WHERE salary > 100")
    assert p["approval_required"] is False  # inside the session: only the copy changes
    p, cr = await change(client, h, ds, "UPDATE employees SET name = 'z'", "employees")  # DANGEROUS
    assert cr["status"] == "executed" and (await current(client, h, ds))["risky"] is True

    out = (await client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h)).json()
    c = out["changes"][0]["change_request"]
    assert c["approval_status"] == "required" and c["approval_reasons"] == ["DANGEROUS changes need an approver"]
    phrase = "employees" if out["changes"][0]["confirmation"] == "type_table_name" else None
    assert (await confirm(client, h, c["id"], phrase))["status"] == "pending_approval"
    assert (await current(client, h, ds))["status"] == "committing"
    r = await client.post(f"/api/approvals/{c['id']}/approve", headers=approver, json={"note": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "executed"
    assert await current(client, h, ds) is None
    assert await rows(client, h, "SELECT name FROM employees") == [["z"]]


@pytest.mark.approvals
async def test_a_rejected_commit_reopens_the_session(client):
    from tests.safety.test_approvals import set_role

    h = await register(client)
    ds = await upload_csv(client, h)
    approver = await register(client)
    await set_role(client, approver, "approver")
    ws = await start(client, h, ds)
    await change(client, h, ds, "DELETE FROM employees", "employees")
    out = (await client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h)).json()
    c = out["changes"][0]["change_request"]
    phrase = "employees" if out["changes"][0]["confirmation"] == "type_table_name" else None
    await confirm(client, h, c["id"], phrase)
    await client.post(f"/api/approvals/{c['id']}/reject", headers=approver, json={"note": "no"})
    again = await current(client, h, ds)
    assert again["status"] == "active" and again["columns_touched"] == {"employees": {
        "id": "delete", "name": "delete", "salary": "delete"}}
    assert await rows(client, h, "SELECT count(*) FROM employees") == [[3]]  # original untouched
    assert await rows(client, h, "SELECT count(*) FROM employees", ds) == [[0]]  # the copy still has the work


@pytest.mark.approvals
async def test_a_write_that_reaches_every_row_needs_approval(client):
    """Regression: the class becomes DANGEROUS after the dry run; approval must follow it."""
    h = await register(client)
    ds = await upload_csv(client, h)
    r = await client.post("/api/sql/preview", headers=h, json={"sql": "UPDATE employees SET name = 'x' WHERE id > 0",
                                                                "datasource_id": ds})
    assert r.json()["statement_class"] == "DANGEROUS" and r.json()["approval_required"] is True


async def test_admin_sessions_commit_without_approval(client):
    h = await register(client)
    await make_admin(client, h)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    await change(client, h, ds, "DELETE FROM employees", "employees")
    out = (await client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h)).json()
    assert out["changes"][0]["change_request"]["approval_status"] == "not_required"


async def test_two_commit_calls_stage_once(client):
    import asyncio

    h = await register(client)
    ds = await upload_csv(client, h)
    ws = await start(client, h, ds)
    await change(client, h, ds, "UPDATE employees SET name = 'x' WHERE id = 1")
    a, b = await asyncio.gather(client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h),
                                client.post(f"/api/work-sessions/{ws['id']}/commit", headers=h))
    ids = {a.json()["changes"][0]["change_request"]["id"], b.json()["changes"][0]["change_request"]["id"]}
    assert a.status_code == b.status_code == 200 and len(ids) == 1
    assert (await current(client, h, ds))["commit_change_request_ids"] == list(ids)
