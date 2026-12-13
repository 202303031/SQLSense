import json
from functools import lru_cache
from pathlib import Path
from typing import List

import sqlglot
import sqlglot.expressions as exp
from fastapi import APIRouter, Depends, HTTPException

from ..db.models import User
from .deps import get_current_user
from .schemas import AttemptRequest, Problem

router = APIRouter(prefix="/api/practice/problems", tags=["practice"])
PROBLEMS_FILE = Path(__file__).resolve().parents[1] / "practice" / "problems.json"


@lru_cache
def _problems() -> dict[str, dict]:
    return {p["id"]: p for p in json.loads(PROBLEMS_FILE.read_text())}


def _public(p: dict) -> Problem:
    return Problem(id=p["id"], title=p["title"], prompt=p["prompt"], schema=p["schema"])


@router.get("", response_model=List[Problem], response_model_by_alias=True)
async def list_problems(current_user: User = Depends(get_current_user)):
    return [_public(p) for p in _problems().values()]


@router.get("/{problem_id}", response_model=Problem, response_model_by_alias=True)
async def get_problem(problem_id: str, current_user: User = Depends(get_current_user)):
    if problem_id not in _problems():
        raise HTTPException(status_code=404, detail="Problem not found")
    return _public(_problems()[problem_id])


def _shape(sql: str) -> list[str]:
    parsed = sqlglot.parse_one(sql, read="postgres")
    if not isinstance(parsed, (exp.Select, exp.Union)):
        raise ValueError("Only SELECT queries are accepted")
    return [e.alias_or_name for e in parsed.selects]


@router.post("/{problem_id}/attempt")
async def attempt_problem(problem_id: str, req: AttemptRequest, current_user: User = Depends(get_current_user)):
    problem = _problems().get(problem_id)
    if not problem:
        raise HTTPException(status_code=404, detail="Problem not found")
    try:
        got = _shape(req.sql)
    except Exception as e:
        return {"passed": False, "expected_shape": {}, "diff": f"Could not parse SQL: {e}"}
    expected = _shape(problem["gold_sql"])
    # TODO(user): problems.json has schemas but no rows, so we can only compare output columns,
    # not result values. Seed sample data per problem to enable a real result-set comparison.
    passed = [c.lower() for c in got] == [c.lower() for c in expected]
    return {
        "passed": passed,
        "expected_shape": {c: "column" for c in expected},
        "diff": None if passed else f"Expected columns {expected}, got {got}",
    }
