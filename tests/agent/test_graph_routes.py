from backend.agent.graph import MAX_REPAIR_ATTEMPTS, route_after_execute, route_after_validate


def test_validate_ok_goes_to_execute():
    assert route_after_validate({"validation_error": None}) == "execute"


def test_validate_error_goes_to_repair_while_attempts_remain():
    assert route_after_validate({"validation_error": "bad", "repair_attempts": 0}) == "repair"
    assert route_after_validate({"validation_error": "bad", "repair_attempts": MAX_REPAIR_ATTEMPTS - 1}) == "repair"


def test_validate_error_fails_when_attempts_exhausted():
    assert route_after_validate({"validation_error": "bad", "repair_attempts": MAX_REPAIR_ATTEMPTS}) == "fail"


def test_execute_ok_goes_to_answer():
    assert route_after_execute({"db_error": None}) == "answer"


def test_execute_error_routes_like_validate():
    assert route_after_execute({"db_error": "boom", "repair_attempts": 1}) == "repair"
    assert route_after_execute({"db_error": "boom", "repair_attempts": MAX_REPAIR_ATTEMPTS}) == "fail"


def test_graph_keeps_no_state_between_runs():
    """Runs are single requests (D31): no checkpointer, so nothing accumulates in memory."""
    from backend.agent.graph import graph

    assert graph.checkpointer is None
