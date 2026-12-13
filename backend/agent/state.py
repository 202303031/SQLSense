from typing import TypedDict, Annotated, List, Optional, Any, Dict
import operator

class AgentState(TypedDict):
    # input
    question: str
    datasource_id: str
    schema_name: str          # u_{user_id}, set by the caller, never by the model

    # understand
    relevant_tables: List[str]
    ddl_context: str
    route: str                          # 'sql' | 'document' (D33)
    passages: List[Dict[str, Any]]      # document chunks for the question: {page, text, ocr, distance}

    # generate / validate
    sql: Optional[str]
    validated_sql: Optional[str]
    validation_error: Optional[str]

    # execute
    columns: List[str]
    rows: List[List[Any]]
    row_count: int
    truncated: bool                   # rows or cells were cut (sandbox row/byte caps)
    truncated_reason: Optional[str]
    db_error: Optional[str]
    last_error_stage: Optional[str]   # 'validate' | 'execute'

    # repair
    repair_attempts: int
    repair_log: List[Dict[str, Any]]    # {attempt, stage, error, previous_sql, new_sql}

    # output
    explanation: Optional[str]
    sources: List[Dict[str, Any]]       # document answers: the passages shown as citations
    failure_stage: Optional[str]

    # telemetry
    model_used: Optional[str]
    timings_ms: Dict[str, int]
    tokens: Dict[str, int]
    trace_id: str
