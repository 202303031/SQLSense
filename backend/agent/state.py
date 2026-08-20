"""Agent state definition for SQLSense."""

from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict):
    # inputs
    question: str
    user_id: str
    datasource_id: str
    schema_name: str

    # understand
    relevant_tables: list[str]
    ddl_context: str

    # generate / validate
    sql: str | None
    validated_sql: str | None
    validation_error: str | None

    # execute
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    db_error: str | None

    # repair
    repair_attempts: int
    repair_log: list[dict]

    # output
    explanation: str | None
    failure_stage: str | None

    # telemetry
    timings_ms: dict[str, int]
    tokens: dict[str, int]
    cost_usd: float
    trace_id: str
