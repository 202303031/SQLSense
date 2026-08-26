from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from .database import AsyncSessionLocal

async def get_isolated_session(schema_name: str) -> AsyncSession:
    """
    Returns an async session that is strictly isolated to the given schema_name.
    It switches to the 'app_readonly' role and sets the search_path.
    """
    session = AsyncSessionLocal()
    
    # We must run these immediately upon opening the connection
    try:
        # SET LOCAL only lasts for the duration of the current transaction.
        # Guard against SQL injection on the schema_name
        if not schema_name.replace('_', '').isalnum():
            raise ValueError("Invalid schema name")
            
        role_name = f"{schema_name}_ro"
        await session.execute(text(f"SET LOCAL role = '{role_name}';"))
        await session.execute(text(f"SET LOCAL search_path = '{schema_name}';"))
        await session.execute(text("SET LOCAL statement_timeout = '10s';"))
        
        return session
    except Exception as e:
        await session.close()
        raise e
