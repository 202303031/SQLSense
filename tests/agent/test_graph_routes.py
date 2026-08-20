"""Tests for agent graph routing logic."""

from __future__ import annotations

from backend.agent.graph import (
    route_after_validate,
    route_after_execute,
    route_after_repair,
    MAX_REPAIR_ATTEMPTS,
)
from backend.agent.state import AgentState


def test_route_after_validate_ok():
    state = {"validation_error": None}
    assert route_after_validate(state) == "execute"


def test_route_after_validate_error():
    state = {"validation_error": "bad SQL"}
    assert route_after_validate(state) == "repair"


def test_route_after_execute_ok():
    state = {"db_error": None}
    assert route_after_execute(state) == "answer"


def test_route_after_execute_error():
    state = {"db_error": "relation does not exist"}
    assert route_after_execute(state) == "repair"


def test_route_after_repair_retry():
    state = {"repair_attempts": 1}
    assert route_after_repair(state) == "generate"


def test_route_after_repair_exhausted():
    state = {"repair_attempts": MAX_REPAIR_ATTEMPTS}
    assert route_after_repair(state) == "fail"
