from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List

from ..db.database import get_db
from ..db.models import User
from .schemas import Problem
from .deps import get_current_user

router = APIRouter(prefix="/api/practice", tags=["practice"])

MOCK_PROBLEMS = [
    {
        "id": "prob_1",
        "datasource_id": "ds_practice_1", # This would be a pre-seeded datasource
        "title": "Employee Salaries",
        "description": "Find the average salary of all employees."
    }
]

@router.get("", response_model=List[Problem])
async def list_problems(current_user: User = Depends(get_current_user)):
    # Returns static practice problems
    return MOCK_PROBLEMS

@router.get("/{problem_id}", response_model=Problem)
async def get_problem(problem_id: str, current_user: User = Depends(get_current_user)):
    for prob in MOCK_PROBLEMS:
        if prob["id"] == problem_id:
            return prob
    raise HTTPException(status_code=404, detail="Problem not found")

@router.post("/{problem_id}/attempt")
async def attempt_problem(problem_id: str, sql: str, current_user: User = Depends(get_current_user)):
    # Very rudimentary mock check just for completeness
    # In a real app, this would execute the SQL and compare the result set
    if "select" in sql.lower():
        return {"passed": True, "expected_shape": {"columns": ["first_name", "last_name", "salary"]}}
    return {"passed": False, "expected_shape": None}
