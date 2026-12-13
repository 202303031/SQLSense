"""evals/run_eval.py: deterministic data, execution scoring, and one run with the fake LLM."""
import importlib.util
import json

from backend.core import llm
from tests.conftest import ROOT

spec = importlib.util.spec_from_file_location("run_eval", f"{ROOT}/evals/run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)

PROBLEMS = json.loads((run_eval.PROBLEMS).read_text())


def test_seed_rows_are_deterministic_and_use_gold_literals():
    p = PROBLEMS[0]
    a, b = run_eval.seed_rows(p), run_eval.seed_rows(p)
    assert a == b and set(a) == {t["name"] for t in p["schema"]["tables"]}
    assert all(len(rows) == run_eval.ROWS_PER_TABLE for rows in a.values())
    assert any("Engineering" in row for row in a["departments"])  # the gold filter matches something


def test_same_result():
    assert run_eval.same_result([[1, "a"], [2, "b"]], [[2, "b"], [1, "a"]], ordered=False)
    assert not run_eval.same_result([[1, "a"], [2, "b"]], [[2, "b"], [1, "a"]], ordered=True)
    assert run_eval.same_result([[1.00001]], [[1]], ordered=False)
    assert not run_eval.same_result([[1]], [[1, 2]], ordered=False)
    assert not run_eval.same_result([[1]], [], ordered=False)
    assert run_eval._is_ordered("SELECT a FROM t ORDER BY a")
    assert not run_eval._is_ordered("SELECT a, row_number() OVER (ORDER BY a) FROM t")


async def test_eval_scores_by_execution(fake_llm):
    p = dict(PROBLEMS[0], id="harness_test")
    ctx = await run_eval.setup_problem(p)
    chain = llm.available_models
    fake_llm.queue += [p["gold_sql"], "ok"]  # generate, answer
    right = await run_eval.evaluate("fake/model", [p], {p["id"]: ctx})
    fake_llm.queue += ["SELECT e.name FROM employees e", "ok"]  # runs, but answers a different question
    wrong = await run_eval.evaluate("fake/model", [p], {p["id"]: ctx})
    assert llm.available_models is chain  # the single-model override is undone
    assert right["correct"] == right["first_try"] == 1 and right["results"][0]["rows"] > 0
    assert wrong["correct"] == 0 and wrong["ran"] == 1 and wrong["results"][0]["status"] == "wrong"
    assert "| `fake/model` | 1/1 | 1/1 | 0/1 | 1/1 |" in run_eval.table([right])


def test_refuses_a_database_it_would_drop_by_mistake(monkeypatch):
    import psycopg
    import pytest

    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: pytest.fail("must not connect"))
    with pytest.raises(SystemExit, match="sqlsense_eval"):
        run_eval.prepare_database("postgresql+psycopg://u:p@localhost:5433/sqlsense")
