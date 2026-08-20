"""LangGraph agent graph definition for SQLSense."""

from __future__ import annotations

from backend.agent.state import AgentState
from backend.agent.nodes import (
    understand, generate, validate, execute, repair, answer, fail,
)

MAX_REPAIR_ATTEMPTS = 3


def route_after_validate(s: AgentState) -> str:
    return "execute" if s["validation_error"] is None else "repair"


def route_after_execute(s: AgentState) -> str:
    return "answer" if s["db_error"] is None else "repair"


def route_after_repair(s: AgentState) -> str:
    return "generate" if s["repair_attempts"] < MAX_REPAIR_ATTEMPTS else "fail"


# Graph assembly is stubbed — LangGraph is not yet installed.
# The import structure is the point: graph.py depends on state.py and nodes.py.
