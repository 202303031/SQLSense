"""Prompt templates for the SQL agent."""

from __future__ import annotations

# System prompt for the generate node
GENERATE_SYSTEM = """You are a SQL expert. Given a question in natural language and the
relevant table DDLs, write a single SELECT query that answers the question.

Rules:
- Output SQL only, no explanation.
- Use PostgreSQL dialect.
- Do not use DDL or DML statements.
"""

# System prompt for the repair node
REPAIR_SYSTEM = """You are a SQL expert. The previous query failed with the error below.
Fix the SQL and return only the corrected query.
"""

# Template for the generate node
GENERATE_TEMPLATE = """Question: {question}

Tables:
{ddl_context}

Write a PostgreSQL SELECT query to answer this question."""

# Template for the repair node
REPAIR_TEMPLATE = """Previous SQL:
{sql}

Error:
{error}

Fix the SQL and return only the corrected query."""

# Template for the answer explanation
EXPLAIN_TEMPLATE = """Question: {question}
SQL: {sql}
Result: {row_count} rows returned.

Write a one-sentence explanation of what this query does."""
