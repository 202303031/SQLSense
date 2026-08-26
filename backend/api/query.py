from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List
import uuid
import json

from ..db.database import get_db, AsyncSessionLocal
from ..db.models import User, Datasource, QueryRun
from .schemas import QueryRequest, QueryRun as QueryRunSchema
from .deps import get_current_user
from ..agent.graph import graph
from ..agent.state import AgentState
from datetime import datetime

router = APIRouter(prefix="/api/query", tags=["query"])

@router.get("/history/{datasource_id}", response_model=List[QueryRunSchema])
async def get_history(
    datasource_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # Verify datasource ownership
    result = await db.execute(
        select(Datasource).where(Datasource.id == datasource_id, Datasource.user_id == current_user.id)
    )
    if not result.scalars().first():
        raise HTTPException(status_code=404, detail="Datasource not found")
        
    runs_result = await db.execute(
        select(QueryRun).where(QueryRun.datasource_id == datasource_id).order_by(QueryRun.created_at.desc())
    )
    return runs_result.scalars().all()

@router.post("")
async def run_query(
    req: QueryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # Verify datasource ownership
    result = await db.execute(
        select(Datasource).where(Datasource.id == req.datasource_id, Datasource.user_id == current_user.id)
    )
    if not result.scalars().first():
        raise HTTPException(status_code=404, detail="Datasource not found")
        
    async def event_generator():
        schema_name = f"u_{current_user.id.replace('-', '')}"
        
        initial_state = {
            "question": req.question,
            "datasource_id": req.datasource_id,
            "schema_name": schema_name,
            "trace_id": str(uuid.uuid4())
        }
        
        config = {"configurable": {"thread_id": str(uuid.uuid4())}}
        
        try:
            # We emit running and completed events for nodes
            async for event in graph.astream_events(initial_state, config=config, version="v2"):
                kind = event["event"]
                node_name = event["name"]
                
                valid_nodes = {"understand", "generate", "validate", "execute", "repair", "answer", "fail"}
                
                if node_name not in valid_nodes:
                    continue
                    
                ts = datetime.utcnow().isoformat()
                
                # We only care about Runnable (the node functions themselves)
                if kind == "on_chat_model_start" or kind == "on_chat_model_stream":
                    continue
                    
                # Note: langgraph v2 emits on_chain_start/end for the nodes
                if kind == "on_chain_start":
                    # Send running status for the node
                    yield "data: " + json.dumps({
                        "step": node_name, 
                        "status": "running",
                        "ts": ts
                    }) + "\n\n"
                    
                elif kind == "on_chain_end":
                    # Node finished, output is in event["data"]["output"]
                    outputs = event["data"].get("output", {})
                    
                    if not isinstance(outputs, dict):
                        continue # Sometimes output is the full state, sometimes delta. If we use mode="updates" it's delta. But in astream_events, it's the node return value.
                        
                    payload = {}
                    if node_name == "understand":
                        payload = {"relevant_tables": outputs.get("relevant_tables", [])}
                    elif node_name == "generate":
                        payload = {"sql": outputs.get("sql", "")}
                    elif node_name == "validate":
                        err = outputs.get("validation_error")
                        payload = {"ok": not err, "reason": err}
                    elif node_name == "execute":
                        err = outputs.get("db_error")
                        payload = {"row_count": outputs.get("row_count", 0), "duration_ms": 0} # We could extract duration if needed
                    elif node_name == "repair":
                        payload = {
                            "attempt": outputs.get("repair_attempts", 1),
                            "db_error": "Error", # Not strictly passed in outputs usually
                            "new_sql": outputs.get("sql", "")
                        }
                    elif node_name == "answer":
                        # Full state is needed here ideally, but answer node just returns explanation.
                        # Wait, the frontend expects answer to have columns, rows, sql, explanation.
                        # Since astream_events gives only node output, we can construct this from the full state 
                        # which we can retrieve.
                        pass
                    elif node_name == "fail":
                        yield "data: " + json.dumps({
                            "step": "error",
                            "status": "completed",
                            "payload": {"message": outputs.get("explanation", "Failed"), "stage": outputs.get("failure_stage", "")},
                            "ts": ts
                        }) + "\n\n"
                        continue

                    # If it's answer, we wait until the end of the stream or fetch full state
                    if node_name == "answer":
                        continue
                        
                    yield "data: " + json.dumps({
                        "step": node_name,
                        "status": "completed",
                        "payload": payload,
                        "ts": ts
                    }) + "\n\n"

            # Fetch final state
            final_state = graph.get_state(config).values
            
            # If we reached answer, yield the final payload
            if "explanation" in final_state and "failure_stage" not in final_state:
                 yield "data: " + json.dumps({
                     "step": "answer",
                     "status": "completed",
                     "payload": {
                         "columns": final_state.get("columns", []),
                         "rows": final_state.get("rows", []),
                         "sql": final_state.get("validated_sql") or final_state.get("sql", ""),
                         "explanation": final_state.get("explanation", ""),
                         "total_ms": sum(final_state.get("timings_ms", {}).values()),
                         "tokens": final_state.get("tokens", {}),
                         "cost_usd": final_state.get("cost_usd", 0)
                     },
                     "ts": datetime.utcnow().isoformat()
                 }) + "\n\n"
                 
            # Save query run to DB
            run = QueryRun(
                id=str(uuid.uuid4()),
                datasource_id=req.datasource_id,
                question=req.question,
                status="done" if "failure_stage" not in final_state else "error",
                final_sql=final_state.get("validated_sql") or final_state.get("sql", ""),
                results={
                    "model_used": final_state.get("model_used"),
                    "columns": final_state.get("columns", []),
                    "row_count": final_state.get("row_count", 0),
                    "explanation": final_state.get("explanation", ""),
                    "total_ms": sum(final_state.get("timings_ms", {}).values()) if "timings_ms" in final_state else 0,
                }
            )
            async with AsyncSessionLocal() as session:
                session.add(run)
                await session.commit()
                 
        except Exception as e:
            yield "data: " + json.dumps({
                "step": "error", 
                "status": "completed", 
                "payload": {"message": str(e), "stage": "unknown"},
                "ts": datetime.utcnow().isoformat()
            }) + "\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
