from pydantic import BaseModel
from typing import Optional, Any, List, Dict


class ConnectDBRequest(BaseModel):
    host: str
    port: int = 3306
    user: str
    password: str
    database: str
    permission: str = "read_only"


class AgentTrace(BaseModel):
    agent: str
    status: str
    detail: Optional[str] = None


class QueryRequest(BaseModel):
    question: str
    session_id: str
    permission: str = "read_only"
    confirmed: bool = False


class QueryResponse(BaseModel):
    sql: Optional[str] = None
    explanation: Optional[str] = None
    data: Optional[List[Dict[str, Any]]] = None
    columns: Optional[List[str]] = None
    row_count: Optional[int] = None
    chart_data: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    requires_confirmation: bool = False
    confirmation_message: Optional[str] = None
    trace: List[AgentTrace] = []
    output_format: str = "table"
    suggestions: Optional[List[str]] = None
