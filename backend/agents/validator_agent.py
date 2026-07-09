import re, sqlite3
from dataclasses import dataclass, field
from backend.agents.llm_client import call_llm, extract_sql

MAX_RETRIES = 2

_SYS = """You are an expert SQL debugger. Fix the failing SQL so it matches the schema exactly.
Return ONLY the corrected SQL. No explanation, no markdown."""

@dataclass
class ValidationResult:
    valid: bool
    sql: str
    error: str = ""
    retries: int = 0
    corrections: list[str] = field(default_factory=list)

def _tables_in_sql(sql: str) -> set[str]:
    pats = [r"\bFROM\s+`?\"?(\w+)`?\"?", r"\bJOIN\s+`?\"?(\w+)`?\"?",
            r"\bUPDATE\s+`?\"?(\w+)`?\"?", r"\bINTO\s+`?\"?(\w+)`?\"?",
            r"\bDELETE\s+FROM\s+`?\"?(\w+)`?\"?"]
    names: set[str] = set()
    for p in pats:
        for m in re.finditer(p, sql, re.IGNORECASE):
            names.add(m.group(1).lower())
    return names

def _static_check(sql: str, schema: dict) -> str:
    known = {t.lower() for t in schema.get("tables", {})}
    # Also accept double-quoted table names
    dq = re.findall(r'"([^"]+)"', sql)
    for n in dq:
        if n.lower() in known: return ""   # found a valid quoted name → skip check
    missing = _tables_in_sql(sql) - known
    if missing: return f"Table(s) not in schema: {', '.join(sorted(missing))}"
    return ""

async def _runtime_check(sql: str, db_type: str, conn_or_cfg) -> str:
    try:
        if db_type == "sqlite":
            conn_or_cfg.execute(f"EXPLAIN QUERY PLAN {sql}")
        else:
            from backend.parsers.db_connector import _conn
            c = _conn(conn_or_cfg)
            try:
                with c.cursor() as cur: cur.execute(f"EXPLAIN {sql}")
            finally: c.close()
        return ""
    except Exception as e:
        return str(e)

async def _fix(sql: str, error: str, summary: str) -> str:
    try:
        raw = await call_llm(_SYS,
            f"Schema:\n{summary}\n\nFailing SQL:\n{sql}\n\nError:\n{error}\n\nCorrected SQL:",
            temperature=0.1, max_tokens=512)
        return extract_sql(raw)
    except Exception as e:
        print(f"[validator] self-correct skipped: {e}")
        return sql

async def validate_sql(sql: str, schema: dict, schema_summary: str,
                       db_type: str, conn_or_cfg) -> ValidationResult:
    cur, retries, corrections = sql, 0, []
    for attempt in range(MAX_RETRIES + 1):
        err = _static_check(cur, schema)
        if err:
            if attempt < MAX_RETRIES:
                fixed = await _fix(cur, err, schema_summary)
                corrections.append(fixed); cur = fixed; retries += 1; continue
            return ValidationResult(False, cur, err, retries, corrections)
        err = await _runtime_check(cur, db_type, conn_or_cfg)
        if err:
            if attempt < MAX_RETRIES:
                fixed = await _fix(cur, err, schema_summary)
                corrections.append(fixed); cur = fixed; retries += 1; continue
            return ValidationResult(False, cur, err, retries, corrections)
        return ValidationResult(True, cur, retries=retries, corrections=corrections)
    return ValidationResult(False, cur, "Max retries exceeded", retries)
