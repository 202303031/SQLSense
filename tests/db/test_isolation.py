"""Per-user schema isolation is enforced by Postgres roles, not by application code."""
import uuid

import pytest
from sqlalchemy import text

from backend.db.database import AsyncSessionLocal
from backend.db.isolation import get_isolated_session


async def _make_user_schema(session, secret: str) -> str:
    schema = f"u_{uuid.uuid4().hex}"
    role = f"{schema}_ro"
    await session.execute(text(f"CREATE SCHEMA {schema}"))
    await session.execute(text(f"CREATE TABLE {schema}.secret_data (id int, secret text)"))
    await session.execute(text(f"INSERT INTO {schema}.secret_data VALUES (1, :s)"), {"s": secret})
    await session.execute(text(f"CREATE ROLE {role} NOLOGIN"))
    await session.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {role}"))
    await session.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}"))
    return schema


async def test_user_cannot_read_other_users_schema():
    async with AsyncSessionLocal() as owner:
        schema_a = await _make_user_schema(owner, "a_secret")
        schema_b = await _make_user_schema(owner, "b_secret")
        await owner.commit()

    session = await get_isolated_session(schema_a)
    try:
        assert (await session.execute(text("SELECT secret FROM secret_data"))).scalar() == "a_secret"
        with pytest.raises(Exception, match="permission denied"):
            await session.execute(text(f"SELECT * FROM {schema_b}.secret_data"))
    finally:
        await session.close()


async def test_read_only_role_cannot_write():
    async with AsyncSessionLocal() as owner:
        schema = await _make_user_schema(owner, "x")
        await owner.commit()
    session = await get_isolated_session(schema)
    try:
        with pytest.raises(Exception, match="permission denied"):
            await session.execute(text("DELETE FROM secret_data"))
    finally:
        await session.close()
