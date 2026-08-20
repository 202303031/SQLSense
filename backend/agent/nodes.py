"""Agent node implementations for SQLSense."""

from __future__ import annotations

from backend.agent.state import AgentState
from backend.agent.prompts import GENERATE_TEMPLATE, REPAIR_TEMPLATE, EXPLAIN_TEMPLATE


def understand(state: AgentState) -> dict:
    """Embed question, search pgvector for relevant tables."""
    # TODO: Implement in Phase 3
    return {"relevant_tables": [], "ddl_context": ""}


def generate(state: AgentState) -> dict:
    """Generate SQL from the question and DDL context."""
    # TODO: Implement in Phase 3
    return {"sql": None}


def validate(state: AgentState) -> dict:
    """Validate generated SQL with sqlglot."""
    # TODO: Implement in Phase 3
    return {"validated_sql": None, "validation_error": None}


def execute(state: AgentState) -> dict:
    """Execute validated SQL under read-only session."""
    # TODO: Implement in Phase 3
    return {"columns": [], "rows": [], "row_count": 0, "db_error": None}


def repair(state: AgentState) -> dict:
    """Repair failed SQL by feeding error back to model."""
    # TODO: Implement in Phase 3
    return {"repair_attempts": state.get("repair_attempts", 0) + 1}


def answer(state: AgentState) -> dict:
    """Package final answer with explanation and telemetry."""
    # TODO: Implement in Phase 3
    return {"explanation": None}


def fail(state: AgentState) -> dict:
    """Return error with failure stage."""
    # TODO: Implement in Phase 3
    return {"failure_stage": "unknown"}
