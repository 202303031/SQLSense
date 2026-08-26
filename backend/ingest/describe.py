import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from sentence_transformers import SentenceTransformer
from backend.core.llm import acompletion
import uuid

# Load model globally to avoid reloading
embedder = SentenceTransformer('all-MiniLM-L6-v2')

async def describe_table(schema_name: str, table_name: str, ds_id: str, db: AsyncSession):
    """
    Generates an LLM description of a table and its columns,
    embeds it, and stores it in the table_embeddings table.
    """
    # 1. Fetch a few sample rows
    # We use a direct string interpolation here but we strictly control schema_name and table_name
    query = f"SELECT * FROM {schema_name}.{table_name} LIMIT 5"
    result = await db.execute(text(query))
    rows = result.fetchall()
    columns = list(result.keys())
    
    # Format a prompt for the LLM
    data_sample = "\n".join([str(row) for row in rows])
    prompt = f"""
    You are a data dictionary assistant. Here is a table named '{table_name}'.
    Columns: {', '.join(columns)}
    Sample Data:
    {data_sample}
    
    Write a concise paragraph describing what this table contains, what the columns mean, 
    and what kinds of business questions it could answer. Do not use markdown.
    """
    
    response = await acompletion(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3
    )
    
    description = response.choices[0].message.content.strip()
    
    # 2. Embed the description
    embedding_text = f"Table: {table_name}\nDescription: {description}"
    vector = embedder.encode(embedding_text).tolist()
    
    # 3. Store in DB
    # We must import here to avoid circular imports
    from backend.db.models import TableEmbedding
    
    emb_record = TableEmbedding(
        id=str(uuid.uuid4()),
        datasource_id=ds_id,
        table_name=table_name,
        description=description,
        embedding=vector
    )
    
    db.add(emb_record)
    await db.commit()
    
    return description
