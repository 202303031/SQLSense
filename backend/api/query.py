import json
import uuid
from datetime import datetime, timezone
from typing import Any, List

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent.graph import graph
from ..audit import log as audit
from ..db.database import AsyncSessionLocal, get_db
from ..db.models import Datasource, QueryRun, User
from ..safety import worksession
from ..safety.errors import TooBusy
from .deps import get_current_user
from .schemas import QueryRequest, QueryRun as QueryRunSchema

router = APIRouter(prefix="/api/query", tags=["query"])

NODES = {"understand", "generate", "validate", "execute", "repair", "answer", "answer_document", "fail"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sse(payload: dict[str, Any]) -> str:
    return "data: " + json.dumps(jsonable_encoder(payload)) + "\n\n"


async def _require_datasource(db: AsyncSession, datasource_id: str, user: User) -> None:
    found = (await db.execute(
        select(Datasource.id).where(Datasource.id == datasource_id, Datasource.user_id == user.id)
    )).first()
    if not found:
        raise HTTPException(status_code=404, detail="Datasource not found")


@router.get("/history", response_model=List[QueryRunSchema])
async def get_history(
    datasource_id: str = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_datasource(db, datasource_id, current_user)
    runs = await db.execute(
        select(QueryRun).where(QueryRun.datasource_id == datasource_id).order_by(QueryRun.created_at.desc())
    )
    return runs.scalars().all()


def _node_payload(node: str, out: dict[str, Any]) -> dict[str, Any]:
    if node == "understand":
        return {"relevant_tables": out.get("relevant_tables", []), "route": out.get("route", "sql"),
                "passages": len(out.get("passages") or [])}
    if node == "generate":
        return {"sql": out.get("sql", "")}
    if node == "validate":
        err = out.get("validation_error")
        return {"ok": not err, "reason": err}
    if node == "execute":
        return {"row_count": out.get("row_count", 0), "duration_ms": out.get("timings_ms", {}).get("execute", 0),
                "db_error": out.get("db_error")}
    if node == "repair":
        last = (out.get("repair_log") or [{}])[-1]
        return {"attempt": out.get("repair_attempts", 1), "db_error": last.get("error"), "new_sql": out.get("sql", "")}
    return {}


async def _scoped_events(scope, initial: dict):
    """The graph's events, run in the edit session's work scope (if any). The scope is set in
    this generator's context, so the tasks LangGraph starts for the nodes inherit it."""
    with worksession.scoped(scope):
        async for ev in graph.astream_events(initial, version="v2"):
            yield ev


@router.post("")
async def run_query(
    req: QueryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    x_session_id: str | None = Header(default=None),
):
    await _require_datasource(db, req.datasource_id, current_user)
    user_id = current_user.id
    schema_name = current_user.schema_name  # from the DB row, never from the request
    scope = await worksession.scope_for(current_user, req.datasource_id)  # edit session: ask the copies (D40)

    async def events():
        initial = {"question": req.question, "datasource_id": req.datasource_id,
                   "schema_name": schema_name, "trace_id": str(uuid.uuid4())}
        try:
            final: dict | None = None
            async for ev in _scoped_events(scope, initial):
                if ev["event"] == "on_chain_end" and not ev.get("parent_ids"):  # the graph run itself
                    final = ev["data"].get("output")
                    continue
                node = ev["name"]
                if node not in NODES or ev["event"] not in ("on_chain_start", "on_chain_end"):
                    continue
                if ev["event"] == "on_chain_start":
                    yield sse({"step": node, "status": "running", "ts": _now()})
                    continue
                out = ev["data"].get("output")
                if not isinstance(out, dict) or node in ("answer", "answer_document", "fail"):
                    continue
                yield sse({"step": node, "status": "completed", "payload": _node_payload(node, out), "ts": _now()})

            if not isinstance(final, dict):
                raise RuntimeError("the agent finished without a final state")
            failed = bool(final.get("failure_stage"))
            kind = final.get("route") or "sql"
            sources = final.get("sources") or []
            sql = final.get("validated_sql") or final.get("sql") or ""
            total_ms = sum(final.get("timings_ms", {}).values())
            if failed:
                yield sse({"step": "error", "status": "completed", "ts": _now(),
                           "payload": {"message": final.get("explanation"), "stage": final.get("failure_stage")}})
            else:
                yield sse({"step": "answer", "status": "completed", "ts": _now(), "payload": {
                    "columns": final.get("columns", []), "rows": final.get("rows", []), "sql": sql,
                    "truncated": final.get("truncated", False), "truncated_reason": final.get("truncated_reason"),
                    "explanation": final.get("explanation", ""), "total_ms": total_ms,
                    "tokens": final.get("tokens", {}), "model_used": final.get("model_used"),
                    "kind": kind, "sources": sources,
                }})

            first_sql = next((r["previous_sql"] for r in final.get("repair_log", [])[:1]), None) or sql
            if kind == "document":  # no SQL ran: log which pages the answer drew on
                await audit.record(
                    user_id=user_id, action_type="nl_query", session_id=x_session_id, datasource_id=req.datasource_id,
                    original_nl_request=req.question, status="executed", duration_ms=total_ms,
                    model_used=final.get("model_used"),
                    plan_json={"route": "document", "pages": [src["page"] for src in sources]},
                )
            else:
                await audit.record(
                    user_id=user_id, action_type="nl_query", session_id=x_session_id, datasource_id=req.datasource_id,
                    original_nl_request=req.question, generated_sql=first_sql, final_sql_executed=sql if not failed else None,
                    statement_class="READ", target_table=final.get("relevant_tables"),
                    rows_affected=final.get("row_count") if not failed else None,
                    status="failed" if failed else "executed",
                    error=final.get("explanation") if failed else None, duration_ms=total_ms,
                    model_used=final.get("model_used"),
                )
            async with AsyncSessionLocal() as session:
                session.add(QueryRun(
                    id=str(uuid.uuid4()), datasource_id=req.datasource_id, question=req.question,
                    status="error" if failed else "done", final_sql=sql,
                    results=jsonable_encoder({
                        "model_used": final.get("model_used"), "columns": final.get("columns", []),
                        "row_count": final.get("row_count", 0), "explanation": final.get("explanation", ""),
                        "total_ms": total_ms, "repair_log": final.get("repair_log", []),
                        "kind": kind, "sources": sources,
                    }),
                ))
                await session.commit()
        except TooBusy as e:  # the stream has started, so this cannot be an HTTP 429
            yield sse({"step": "error", "status": "completed", "ts": _now(),
                       "payload": {"message": str(e), "stage": "busy", "status_code": e.status_code}})
        except Exception as e:
            yield sse({"step": "error", "status": "completed", "ts": _now(),
                       "payload": {"message": f"{type(e).__name__}: {e}", "stage": "internal"}})

    return StreamingResponse(events(), media_type="text/event-stream")
