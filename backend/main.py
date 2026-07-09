"""
DB Copilot — FastAPI Backend
Supports: SQL file upload, Excel/CSV upload, live MySQL connection
"""
import uuid, threading, sqlite3, re
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse

from backend.config import settings
from backend.models import ConnectDBRequest, QueryRequest, QueryResponse, AgentTrace

from backend.parsers.sql_file_parser   import parse_sql_file
from backend.parsers.excel_csv_parser  import parse_excel_csv
from backend.parsers.db_connector      import test_connection, extract_mysql_schema

from backend.agents.schema_agent    import build_schema_summary, build_rich_schema_summary, get_relevant_schema
from backend.agents.intent_agent    import classify_intent, generate_suggestions
from backend.agents.sql_generator   import generate_sql
from backend.agents.safety_agent    import check_safety
from backend.agents.validator_agent import validate_sql
from backend.agents.execution_agent import execute_query
from backend.agents.llm_client      import call_llm


# ── Session storage ──────────────────────────────────────────────────────────

@dataclass
class Session:
    db_type:     str          # "sqlite" | "mysql"
    schema:      dict
    source_name: str = ""
    permission:  str = "read_only"
    sqlite_conn: Optional[sqlite3.Connection] = None
    mysql_cfg:   Optional[dict] = None
    lock:        threading.Lock = field(default_factory=threading.Lock)

_sessions: dict[str, Session] = {}

def _new_id() -> str: return str(uuid.uuid4())
def _get(sid: str) -> Session:
    s = _sessions.get(sid)
    if not s: raise HTTPException(404, "Session not found. Please reconnect.")
    return s


# ── App ──────────────────────────────────────────────────────────────────────

app = FastAPI(title="DB Copilot", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_FE = Path(__file__).parent.parent / "frontend"
if _FE.exists():
    app.mount("/static", StaticFiles(directory=str(_FE)), name="static")

@app.get("/")
async def index():
    idx = _FE / "index.html"
    return FileResponse(str(idx)) if idx.exists() else JSONResponse({"status":"DB Copilot API running"})


# ── Upload SQL file ──────────────────────────────────────────────────────────

@app.post("/upload-schema")
async def upload_schema(file: UploadFile = File(...), permission: str = Form("read_only")):
    if not file.filename.lower().endswith(".sql"):
        raise HTTPException(400, "Only .sql files accepted here. Use /upload-data for Excel/CSV.")
    raw = await file.read()
    try:    content = raw.decode("utf-8-sig")
    except: content = raw.decode("latin-1")
    if not content.strip():
        raise HTTPException(400, "File is empty.")
    schema, conn = parse_sql_file(content)
    if not schema["tables"]:
        raise HTTPException(422, "No CREATE TABLE statements found. Check that the file is a valid SQL dump.")
    sid = _new_id()
    _sessions[sid] = Session("sqlite", schema, file.filename, permission, sqlite_conn=conn)
    return {"session_id":sid,"schema":schema,"tables_found":len(schema["tables"]),
            "source_name":file.filename,"message":f"Loaded {len(schema['tables'])} table(s) from {file.filename}"}


@app.post("/add-file/{session_id}")
async def add_sql_file(session_id: str, file: UploadFile = File(...)):
    """Merge an additional .sql file into an existing SQLite session."""
    s = _get(session_id)
    if s.db_type != "sqlite": raise HTTPException(400, "add-file only works in SQL file mode.")
    raw = await file.read()
    try:    content = raw.decode("utf-8-sig")
    except: content = raw.decode("latin-1")

    from backend.parsers.sql_file_parser import _split_stmts, _parse_create_table, _clean_insert
    content = re.sub(r"/\*.*?\*/"," ",content,flags=re.DOTALL)
    content = re.sub(r"--[^\n]*","",content); content = re.sub(r"#[^\n]*","",content)
    new_schema: dict = {"tables":{},"relationships":[]}
    with s.lock:
        for stmt in _split_stmts(content):
            stmt = stmt.strip()
            if not stmt: continue
            up = stmt.upper().lstrip()
            if re.match(r"CREATE\s+(?:TEMPORARY\s+)?TABLE\b", up):
                ddl = _parse_create_table(stmt, new_schema)
                if ddl:
                    try: s.sqlite_conn.execute(ddl)
                    except Exception: pass
            elif re.match(r"INSERT\s+(?:IGNORE\s+)?INTO\b", up):
                c = _clean_insert(stmt)
                if c:
                    try: s.sqlite_conn.execute(c)
                    except Exception: pass
        s.sqlite_conn.commit()
    for tname, tinfo in new_schema["tables"].items():
        s.schema["tables"].setdefault(tname, tinfo)
    s.schema["relationships"].extend(new_schema.get("relationships",[]))
    return {"session_id":session_id,"tables_found":len(s.schema["tables"]),
            "new_tables":list(new_schema["tables"].keys()),
            "message":f"Merged {file.filename}: {len(new_schema['tables'])} table(s) added."}


# ── Upload Excel / CSV ───────────────────────────────────────────────────────

_ALLOWED_DATA_EXTS = {".xlsx",".xlsm",".xls",".csv"}

@app.post("/upload-data")
async def upload_data(file: UploadFile = File(...), permission: str = Form("read_only")):
    """
    Accept .xlsx / .xlsm / .csv — parse, auto-detect types, load into SQLite.
    Each Excel sheet becomes a separate table.
    """
    fname = file.filename.lower()
    ext   = "." + fname.rsplit(".",1)[-1] if "." in fname else ""
    if ext not in _ALLOWED_DATA_EXTS:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Accepted: .xlsx, .csv, .sql")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "File is empty.")
    try:
        schema, conn = parse_excel_csv(raw, file.filename)
    except Exception as exc:
        raise HTTPException(422, f"Could not parse file: {exc}")
    if not schema["tables"]:
        raise HTTPException(422, "No data found in the file. Make sure the first row contains headers.")
    sid = _new_id()
    _sessions[sid] = Session("sqlite", schema, file.filename, permission, sqlite_conn=conn)

    # Row count summary
    table_info = {}
    for tname in schema["tables"]:
        try:
            cur = conn.execute(f'SELECT COUNT(*) FROM "{tname}"')
            table_info[tname] = cur.fetchone()[0]
        except Exception:
            table_info[tname] = 0

    return {"session_id":sid,"schema":schema,"tables_found":len(schema["tables"]),
            "table_row_counts":table_info,"source_name":file.filename,
            "message":f"Loaded {sum(table_info.values()):,} rows across {len(schema['tables'])} sheet(s) from {file.filename}"}


# ── Connect live MySQL ───────────────────────────────────────────────────────

@app.post("/connect-db")
async def connect_db(req: ConnectDBRequest):
    cfg = {"host":req.host,"port":req.port,"user":req.user,"password":req.password,"database":req.database}
    try:    test_connection(cfg)
    except Exception as e: raise HTTPException(400, f"Cannot connect: {e}")
    try:    schema = extract_mysql_schema(cfg)
    except Exception as e: raise HTTPException(500, f"Schema extraction failed: {e}")
    if not schema["tables"]: raise HTTPException(422, "No tables found in that database.")
    sid = _new_id()
    _sessions[sid] = Session("mysql", schema, req.database, req.permission, mysql_cfg=cfg)
    return {"session_id":sid,"schema":schema,"tables_found":len(schema["tables"]),
            "source_name":req.database,
            "message":f"Connected to MySQL '{req.database}': {len(schema['tables'])} table(s)"}


# ── Get schema / session info ────────────────────────────────────────────────

@app.get("/schema/{session_id}")
async def get_schema(session_id: str):
    s = _get(session_id)
    return {"schema":s.schema,"db_type":s.db_type,"permission":s.permission,
            "source_name":s.source_name,"tables_found":len(s.schema["tables"])}

@app.get("/suggestions/{session_id}")
async def get_suggestions(session_id: str):
    """Generate 5 starter BA questions based on the schema profile."""
    s = _get(session_id)
    conn = s.sqlite_conn if s.db_type == "sqlite" else None
    rich = build_rich_schema_summary(s.schema, conn)
    suggestions = await generate_suggestions(rich)
    return {"suggestions": suggestions}


# ── Query endpoint ───────────────────────────────────────────────────────────

_EXPLAIN_SYS = """You are a business intelligence analyst assistant.
Given the question, the SQL that ran, and the results, write a sharp 2-4 sentence
plain-English insight — what does this tell the business? Highlight any notable numbers,
patterns, or anomalies. Do not repeat the SQL."""

@app.post("/query", response_model=QueryResponse)
async def run_query(req: QueryRequest):
    s   = _get(req.session_id)
    coc = s.sqlite_conn if s.db_type == "sqlite" else s.mysql_cfg
    trace: list[AgentTrace] = []

    # ── 1. Intent ──────────────────────────────────────────────────────────
    try:
        conn_for_stats = s.sqlite_conn if s.db_type == "sqlite" else None
        schema_summary = build_rich_schema_summary(s.schema, conn_for_stats)
        intent = await classify_intent(req.question, schema_summary)
        trace.append(AgentTrace(agent="Intent", status="done",
                                detail=f"{intent['query_type']} / {intent['output_format']} / {intent.get('analysis_type','')}"))
    except Exception as e:
        trace.append(AgentTrace(agent="Intent", status="error", detail=str(e)))
        return QueryResponse(error=f"Intent agent failed: {e}", trace=trace)

    # ── 2. SQL Generation ──────────────────────────────────────────────────
    try:
        relevant = get_relevant_schema(s.schema, intent.get("relevant_tables",[]), conn_for_stats)
        sql = await generate_sql(
            question=req.question, relevant_schema=relevant,
            query_type=intent["query_type"], permission=req.permission,
            db_type=s.db_type, analysis_type=intent.get("analysis_type"))
        trace.append(AgentTrace(agent="SQL Generator", status="done", detail=sql[:120]))
    except Exception as e:
        trace.append(AgentTrace(agent="SQL Generator", status="error", detail=str(e)))
        return QueryResponse(error=f"SQL generation failed: {e}", trace=trace)

    # ── 3. Safety ──────────────────────────────────────────────────────────
    safety = check_safety(sql, req.permission, req.confirmed)
    if not safety.allowed:
        trace.append(AgentTrace(agent="Safety", status="error", detail=safety.blocked_reason))
        return QueryResponse(sql=sql, error=safety.blocked_reason, trace=trace)
    if safety.requires_confirmation:
        trace.append(AgentTrace(agent="Safety", status="skipped", detail="awaiting confirmation"))
        return QueryResponse(sql=sql, requires_confirmation=True,
                             confirmation_message=safety.confirmation_message, trace=trace)
    trace.append(AgentTrace(agent="Safety", status="done"))

    # ── 4. Validation ──────────────────────────────────────────────────────
    try:
        with s.lock:
            v = await validate_sql(sql, s.schema, relevant, s.db_type, coc)
        if not v.valid:
            trace.append(AgentTrace(agent="Validator", status="error", detail=v.error))
            return QueryResponse(sql=sql, error=f"SQL validation failed: {v.error}", trace=trace)
        trace.append(AgentTrace(agent="Validator", status="done",
                                detail=f"{v.retries} retries" if v.retries else "clean"))
        sql = v.sql
    except Exception as e:
        trace.append(AgentTrace(agent="Validator", status="error", detail=str(e)))
        return QueryResponse(sql=sql, error=f"Validation error: {e}", trace=trace)

    # ── 5. Execution ───────────────────────────────────────────────────────
    try:
        with s.lock:
            result = await execute_query(sql, s.db_type, coc,
                                         chart_type=intent.get("chart_type"),
                                         output_format=intent.get("output_format","table"))
        trace.append(AgentTrace(agent="Execution", status="done",
                                detail=f"{result.get('row_count',0)} rows"))
    except Exception as e:
        trace.append(AgentTrace(agent="Execution", status="error", detail=str(e)))
        return QueryResponse(sql=sql, error=f"Execution failed: {e}", trace=trace)

    # ── 6. Response / Insight ──────────────────────────────────────────────
    explanation = ""
    try:
        preview = str(result.get("rows",[])[:5])
        explanation = await call_llm(_EXPLAIN_SYS,
            f"Question: {req.question}\nSQL: {sql}\nRows: {result.get('row_count')}\nSample: {preview}",
            temperature=0.35, max_tokens=300)
        trace.append(AgentTrace(agent="Insight", status="done"))
    except Exception:
        explanation = f"Query returned {result.get('row_count',0)} row(s)."
        trace.append(AgentTrace(agent="Insight", status="skipped", detail="LLM timeout"))

    return QueryResponse(
        sql=sql, explanation=explanation,
        data=result.get("rows"), columns=result.get("columns"),
        row_count=result.get("row_count"), chart_data=result.get("chart_data"),
        output_format=result.get("output_format","table"), trace=trace)
