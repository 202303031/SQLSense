from langgraph.graph import END, StateGraph

from backend.agent.nodes import answer, answer_document, execute, fail, generate, repair, understand, validate
from backend.agent.state import AgentState
from backend.core.config import cfg

MAX_REPAIR_ATTEMPTS = int(cfg("agent", "max_repair_attempts", default=3))


def _on_error(s: AgentState) -> str:
    return "repair" if s.get("repair_attempts", 0) < MAX_REPAIR_ATTEMPTS else "fail"


def route_after_understand(s: AgentState) -> str:
    return "answer_document" if s.get("route") == "document" else "generate"


def route_after_validate(s: AgentState) -> str:
    return "execute" if s.get("validation_error") is None else _on_error(s)


def route_after_execute(s: AgentState) -> str:
    return "answer" if s.get("db_error") is None else _on_error(s)


def build_graph(start_at: str = "understand"):
    """No checkpointer: every run is one request, nothing resumes it, and the final state is
    read from the run's own output (D31). `start_at="generate"` skips table lookup for callers
    that put `relevant_tables` and `ddl_context` in the initial state (the eval harness).
    After understand, a question about a PDF's text goes to answer_document instead (D33)."""
    if start_at not in ("understand", "generate"):
        raise ValueError(f"start_at must be 'understand' or 'generate', not {start_at!r}")
    b = StateGraph(AgentState)
    nodes = [("generate", generate), ("validate", validate), ("execute", execute), ("repair", repair),
             ("answer", answer), ("fail", fail)]
    first = [("understand", understand), ("answer_document", answer_document)] if start_at == "understand" else []
    for name, fn in first + nodes:
        b.add_node(name, fn)
    b.set_entry_point(start_at)
    if start_at == "understand":
        b.add_conditional_edges("understand", route_after_understand, ["generate", "answer_document"])
        b.add_edge("answer_document", END)
    b.add_edge("generate", "validate")
    b.add_conditional_edges("validate", route_after_validate, ["execute", "repair", "fail"])
    b.add_conditional_edges("execute", route_after_execute, ["answer", "repair", "fail"])
    # Repaired SQL goes straight back to validation; regenerating from scratch would throw the fix away.
    b.add_edge("repair", "validate")
    b.add_edge("answer", END)
    b.add_edge("fail", END)
    return b.compile()


graph = build_graph()
