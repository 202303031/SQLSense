"""Per-user schema isolation is enforced by Postgres roles, not by application code."""
import uuid

import pytest
from sqlalchemy import text

from backend.db.database import AsyncSessionLocal
from backend.db.isolation import adopt_table, provision_user_schema
from backend.safety import sandbox


async def _make_user_schema(secret: str) -> str:
    """What registration and upload do, as the runtime role."""
    schema = f"u_{uuid.uuid4().hex}"
    async with AsyncSessionLocal() as owner:
        await provision_user_schema(owner, schema)
        await owner.execute(text(f"CREATE TABLE {schema}.secret_data (id int, secret text)"))
        await owner.execute(text(f"INSERT INTO {schema}.secret_data VALUES (1, :s)"), {"s": secret})
        await adopt_table(owner, schema, "secret_data")
        await owner.commit()
    return schema


async def test_user_cannot_read_other_users_schema():
    schema_a = await _make_user_schema("a_secret")
    schema_b = await _make_user_schema("b_secret")
    async with sandbox.ro_session(schema_a) as session:
        assert (await session.execute(text("SELECT secret FROM secret_data"))).scalar() == "a_secret"
        with pytest.raises(Exception, match="permission denied"):
            await session.execute(text(f"SELECT * FROM {schema_b}.secret_data"))


async def test_read_only_role_cannot_write():
    schema = await _make_user_schema("x")
    async with sandbox.ro_session(schema) as session:
        with pytest.raises(Exception, match="permission denied|read-only transaction"):
            await session.execute(text("DELETE FROM secret_data"))
