"""Test setup.

Tests run against a dedicated database (TEST_DATABASE_URL, default `sqlsense_test` on the
docker-compose Postgres). It is dropped and re-created, then migrated, once per session.
The LLM and embedder are replaced by deterministic fakes unless a test is marked `live`.
"""
from __future__ import annotations

import os
import re
import uuid
from types import SimpleNamespace

import pytest

TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://app_owner:changeme@localhost:5433/sqlsense_test"
)
os.environ["DATABASE_URL"] = TEST_DB_URL  # must happen before any backend import builds the engine
os.environ.setdefault("JWT_SECRET", "test-secret-0123456789abcdef0123456789")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _recreate_database() -> None:
    import psycopg
    from sqlalchemy.engine import make_url

    url = make_url(TEST_DB_URL)
    admin = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{url.database}"')
    # Per-user roles are cluster-wide and may belong to the dev database too, so they are
    # never dropped here. Their names are random UUIDs, so leftovers cannot collide.


def pytest_sessionstart(session):
    from alembic import command
    from alembic.config import Config

    _recreate_database()
    cfg = Config(os.path.join(ROOT, "backend", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "backend", "alembic"))
    command.upgrade(cfg, "head")


# ---------------------------------------------------------------- fake LLM

class FakeLLM:
    """Answers each prompt type with something plausible. Push to `queue` to script
    exact responses (e.g. broken SQL to exercise the repair loop)."""

    def __init__(self) -> None:
        self.queue: list[str] = []
        self.calls: list[str] = []

    def _default(self, prompt: str) -> str:
        if "data-dictionary" in prompt:
            return "A table of employees and their salaries."
        if "Write one SQL query" in prompt or "Fix it" in prompt:
            table = re.search(r"CREATE TABLE (\w+)", prompt)
            return f"SELECT AVG(salary) AS avg_salary FROM {table.group(1) if table else 'missing'}"
        return "The average salary is 200."

    async def __call__(self, messages, **kwargs):
        prompt = messages[-1]["content"]
        self.calls.append(prompt)
        content = self.queue.pop(0) if self.queue else self._default(prompt)
        resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(total_tokens=10),
        )
        resp._meta_model_used = "fake/test"
        return resp


@pytest.fixture(autouse=True)
def fake_llm(request, monkeypatch):
    if request.node.get_closest_marker("live"):
        yield None
        return
    fake = FakeLLM()
    import backend.agent.nodes as nodes
    import backend.ingest.describe as describe

    monkeypatch.setattr(nodes, "acompletion", fake)
    monkeypatch.setattr(describe, "acompletion", fake)
    monkeypatch.setattr(nodes, "embed", lambda _t: None)
    monkeypatch.setattr(describe, "embed", lambda _t: None)
    yield fake


# ---------------------------------------------------------------- API helpers

@pytest.fixture
async def client():
    import httpx
    from backend.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=120) as c:
        yield c


async def register(client, email: str | None = None) -> dict[str, str]:
    r = await client.post("/api/auth/register",
                          json={"email": email or f"{uuid.uuid4().hex[:10]}@test.io", "password": "pw-123456"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def upload_csv(client, headers, name: str = "employees", body: bytes | None = None) -> str:
    body = body or b"id,name,salary\n1,ann,100\n2,bob,200\n3,cy,300\n"
    r = await client.post("/api/datasources/upload", headers=headers,
                          files={"file": (f"{name}.csv", body, "text/csv")}, data={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def ask(client, headers, datasource_id: str, question: str) -> list[dict]:
    import json

    events = []
    async with client.stream("POST", "/api/query", headers=headers,
                             json={"datasource_id": datasource_id, "question": question}) as s:
        assert s.status_code == 200
        async for line in s.aiter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


async def make_admin(client, headers) -> None:
    from sqlalchemy import text
    from backend.db.database import AsyncSessionLocal

    me = (await client.get("/api/auth/me", headers=headers)).json()["user"]
    async with AsyncSessionLocal() as s:
        await s.execute(text("UPDATE users SET role = 'admin' WHERE id = :id"), {"id": me["id"]})
        await s.commit()


async def run_sql(client, headers, sql: str, ds: str | None = None):
    return await client.post("/api/sql/run", headers=headers, json={"sql": sql, "datasource_id": ds})


async def rows_of(client, headers, sql: str) -> list:
    r = await run_sql(client, headers, sql)
    assert r.status_code == 200, r.text
    return r.json()["rows"]
