"""End-to-end smoke: register -> upload CSV -> ask -> get a correct answer."""
import pytest

from tests.conftest import ask, register, upload_csv


async def test_health(client):
    r = await client.get("/health")
    assert r.json()["checks"]["db"]["ok"] is True


async def test_upload_then_ask(client, fake_llm):
    h = await register(client)
    ds = await upload_csv(client, h)

    schema = (await client.get(f"/api/datasources/{ds}/schema", headers=h)).json()
    assert schema["tables"][0]["name"] == "employees"
    assert [c["name"] for c in schema["tables"][0]["columns"]] == ["id", "name", "salary"]

    events = await ask(client, h, ds, "What is the average salary?")
    final = events[-1]
    assert final["step"] == "answer", final
    assert final["payload"]["columns"] == ["avg_salary"]
    assert float(final["payload"]["rows"][0][0]) == 200.0

    hist = (await client.get(f"/api/query/history?datasource_id={ds}", headers=h)).json()
    assert hist[0]["status"] == "done" and "avg" in hist[0]["sql"].lower()


async def test_repair_loop_uses_repaired_sql(client, fake_llm):
    h = await register(client)
    ds = await upload_csv(client, h)
    fake_llm.queue = ["SELECT AVG(wage) FROM employees"]  # bad column; repair uses the default (good) SQL
    events = await ask(client, h, ds, "average salary?")
    steps = [e["step"] for e in events if e["status"] == "completed"]
    assert "repair" in steps and steps[-1] == "answer"
    assert steps.count("generate") == 1  # the fix is validated directly, not regenerated


async def test_gives_up_after_max_repairs(client, fake_llm):
    h = await register(client)
    ds = await upload_csv(client, h)
    fake_llm.queue = ["SELECT nope FROM employees"] * 4
    events = await ask(client, h, ds, "anything")
    assert events[-1]["step"] == "error"
    assert events[-1]["payload"]["stage"] == "validate"


async def test_large_csv_keeps_every_chunk(client):
    """Regression: the old loader replaced the table on every 10k-row chunk."""
    h = await register(client)
    body = b"id,v\n" + b"".join(f"{i},{i % 7}\n".encode() for i in range(25_000))
    ds = await upload_csv(client, h, name="big", body=body)
    listed = (await client.get("/api/datasources", headers=h)).json()
    assert next(d for d in listed if d["id"] == ds)["row_count"] == 25_000
    prev = (await client.get(f"/api/datasources/{ds}/preview?table=big&limit=5", headers=h)).json()
    assert prev["columns"] == ["id", "v"] and len(prev["rows"]) == 5


async def test_user_cannot_see_other_users_datasource(client):
    a, b = await register(client), await register(client)
    ds = await upload_csv(client, a)
    assert (await client.get(f"/api/datasources/{ds}/schema", headers=b)).status_code == 404
    assert (await client.post("/api/query", headers=b, json={"datasource_id": ds, "question": "x"})).status_code == 404


async def test_me_and_bad_token(client):
    h = await register(client)
    assert (await client.get("/api/auth/me", headers=h)).status_code == 200
    assert (await client.get("/api/auth/me", headers={"Authorization": "Bearer junk"})).status_code == 401


@pytest.mark.live
async def test_live_llm_answers(client):
    h = await register(client)
    ds = await upload_csv(client, h)
    events = await ask(client, h, ds, "What is the average salary?")
    assert events[-1]["step"] == "answer", events[-1]
    assert float(events[-1]["payload"]["rows"][0][0]) == 200.0


async def test_register_validates_email_and_password(client):
    import uuid

    email = f"{uuid.uuid4().hex[:8]}@test.io"
    assert (await client.post("/api/auth/register", json={"email": email, "password": "short"})).status_code == 422
    assert (await client.post("/api/auth/register", json={"email": "not-an-email", "password": "long-enough"})).status_code == 422
    r = await client.post("/api/auth/register", json={"email": email, "password": "long-enough"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "editor"
    assert (await client.post("/api/auth/register", json={"email": email, "password": "long-enough"})).status_code == 400
    assert (await client.post("/api/auth/login", json={"email": email, "password": "wrong-one"})).status_code == 401
