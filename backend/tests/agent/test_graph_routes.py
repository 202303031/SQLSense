from backend.agent.graph import route_after_validate, route_after_execute, route_after_repair

def test_route_after_validate():
    # If no validation error, go to execute
    assert route_after_validate({"validation_error": None}) == "execute"
    # If validation error, go to repair
    assert route_after_validate({"validation_error": "Syntax error"}) == "repair"

def test_route_after_execute():
    # If no db error, go to answer
    assert route_after_execute({"db_error": None}) == "answer"
    # If db error, go to repair
    assert route_after_execute({"db_error": "Table not found"}) == "repair"

def test_route_after_repair():
    # Max attempts is 3. 
    # If we have tried 0, 1, 2 times, we go to generate
    assert route_after_repair({"repair_attempts": 0}) == "generate"
    assert route_after_repair({"repair_attempts": 1}) == "generate"
    assert route_after_repair({"repair_attempts": 2}) == "generate"
    # If we have tried 3 times, we fail
    assert route_after_repair({"repair_attempts": 3}) == "fail"
    assert route_after_repair({"repair_attempts": 4}) == "fail"
