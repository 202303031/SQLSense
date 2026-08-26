from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from backend.agent.state import AgentState
from backend.agent.nodes import (
    understand, generate, validate, execute, repair, answer, fail
)

MAX_REPAIR_ATTEMPTS = 3

def route_after_validate(s: AgentState) -> str:
    return "execute" if s.get("validation_error") is None else "repair"

def route_after_execute(s: AgentState) -> str:
    return "answer" if s.get("db_error") is None else "repair"

def route_after_repair(s: AgentState) -> str:
    return "generate" if s.get("repair_attempts", 0) < MAX_REPAIR_ATTEMPTS else "fail"

builder = StateGraph(AgentState)

builder.add_node("understand", understand)
builder.add_node("generate", generate)
builder.add_node("validate", validate)
builder.add_node("execute", execute)
builder.add_node("repair", repair)
builder.add_node("answer", answer)
builder.add_node("fail", fail)

builder.set_entry_point("understand")

builder.add_edge("understand", "generate")
builder.add_edge("generate", "validate")

builder.add_conditional_edges(
    "validate",
    route_after_validate,
    {"execute": "execute", "repair": "repair"}
)

builder.add_conditional_edges(
    "execute",
    route_after_execute,
    {"answer": "answer", "repair": "repair"}
)

builder.add_conditional_edges(
    "repair",
    route_after_repair,
    {"generate": "generate", "fail": "fail"}
)

builder.add_edge("answer", END)
builder.add_edge("fail", END)

graph = builder.compile(checkpointer=MemorySaver())
