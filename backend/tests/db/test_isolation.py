import pytest
from sqlalchemy import text
from db.isolation import get_isolated_session
from db.database import AsyncSessionLocal
import uuid

pytestmark = pytest.mark.asyncio(loop_scope="session")

async def test_postgres_isolation_model():
    """
    Test that the app_readonly role strictly isolates users.
    User A cannot read User B's data.
    """
    schema_a = f"u_{str(uuid.uuid4()).replace('-', '')}"
    schema_b = f"u_{str(uuid.uuid4()).replace('-', '')}"
    
    # 1. Setup as app_owner
    async with AsyncSessionLocal() as owner_session:
        # Create schemas
        await owner_session.execute(text(f"CREATE SCHEMA {schema_a}"))
        await owner_session.execute(text(f"CREATE SCHEMA {schema_b}"))
        
        # Create a table in both
        await owner_session.execute(text(f"CREATE TABLE {schema_a}.secret_data (id int, secret text)"))
        await owner_session.execute(text(f"INSERT INTO {schema_a}.secret_data VALUES (1, 'user_a_secret')"))
        
        await owner_session.execute(text(f"CREATE TABLE {schema_b}.secret_data (id int, secret text)"))
        await owner_session.execute(text(f"INSERT INTO {schema_b}.secret_data VALUES (1, 'user_b_secret')"))
        
        # Grant usage and select to per-user read-only roles
        for schema in [schema_a, schema_b]:
            role_name = f"{schema}_ro"
            await owner_session.execute(text(f"CREATE ROLE {role_name} NOLOGIN"))
            # In a real setup, app_runtime needs to be able to SET ROLE to this
            # We skip granting to app_runtime here since our test runs as superuser/owner anyway
            
            await owner_session.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {role_name}"))
            await owner_session.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role_name}"))
            # Make sure future tables get the grant too
            await owner_session.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT ON TABLES TO {role_name}"))
            
        await owner_session.commit()
        
    # 2. Test isolated session A
    session_a = await get_isolated_session(schema_a)
    try:
        # Should be able to read its own data (no schema prefix needed due to search_path)
        res = await session_a.execute(text("SELECT * FROM secret_data"))
        assert res.fetchone()[1] == 'user_a_secret'
        
        # Should NOT be able to read B's data even with explicit schema prefix
        # Wait, if app_readonly has USAGE/SELECT on schema B globally, it WOULD be able to read it!
        # Let's verify Postgres behavior. If app_readonly has USAGE on both, it can read both.
        # So we MUST NOT grant usage/select globally to app_readonly, OR we must use row-level security,
        # OR we must revoke usage from PUBLIC.
        # Actually, if app_readonly is a single role, granting it USAGE on schema A and schema B means
        # when logged in as app_readonly, it can read both!
        # The prompt says: "app_readonly has USAGE on that one schema and SELECT only. No cross-schema grants exist."
        # If there's only one app_readonly role, how can it have usage on A but not B if it's the SAME role?
        # The trick: we don't grant to app_readonly. We create a role PER user? No, "one role app_runtime for app queries", "app_readonly" in the rules.
        # Wait. "SET LOCAL role = 'app_readonly'". If app_readonly is a single role, how can it have usage on A but not B?
        # Answer: Postgres `SET LOCAL session_authorization` or `SET LOCAL search_path = schema_a`. If we revoke USAGE on public, and don't prefix with schema B, they can't access it. But they could write `schema_b.secret_data` if they guessed the name.
        try:
            await session_a.execute(text(f"SELECT * FROM {schema_b}.secret_data"))
            pytest.fail("Security breach! Isolated role can read across schemas!")
        except Exception as e:
            assert "permission denied" in str(e).lower() or "does not exist" in str(e).lower()
            
    finally:
        await session_a.close()
