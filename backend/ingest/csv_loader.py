import pandas as pd
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy import text
import re

async def ingest_csv(file_path: str, table_name: str, schema_name: str, engine: AsyncEngine):
    """
    Ingests a CSV file into the given Postgres schema.
    Uses pandas to chunk and infer types, then writes to SQL.
    """
    # Clean table name
    clean_table_name = re.sub(r'[^a-zA-Z0-9_]', '_', table_name.lower())
    
    # Read the first chunk to get columns
    df_preview = pd.read_csv(file_path, nrows=5)
    
    # Clean column names (lowercase, replace spaces/special chars with _)
    def clean_col(c):
        return re.sub(r'[^a-zA-Z0-9_]', '_', str(c).strip().lower())
        
    df_preview.columns = [clean_col(c) for c in df_preview.columns]
    
    # Actually stream and ingest
    chunk_size = 10000
    is_first = True
    
    async with engine.begin() as conn:
        # Create schema if it somehow doesn't exist (though it should be created on user registration)
        await conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema_name}"))
        
        # We need to run pandas to_sql synchronously, so we use run_sync
        def write_to_db(connection):
            for chunk in pd.read_csv(file_path, chunksize=chunk_size):
                chunk.columns = [clean_col(c) for c in chunk.columns]
                # If first chunk, replace table. Otherwise append.
                if_exists = 'replace' if is_first else 'append'
                
                chunk.to_sql(
                    name=clean_table_name,
                    con=connection,
                    schema=schema_name,
                    if_exists=if_exists,
                    index=False,
                    method='multi' # faster insertion
                )
                
        await conn.run_sync(write_to_db)
        
    return clean_table_name
