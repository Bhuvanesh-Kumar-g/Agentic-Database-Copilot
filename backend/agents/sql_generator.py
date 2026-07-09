"""
SQL Generator Agent
-------------------
Generates SQL from the user question + rich schema context + permission level.
The system prompt is dynamically composed to include full data profile so the
LLM can write accurate, business-relevant queries.
"""
from backend.agents.llm_client import call_llm, extract_sql

_PERMISSION_HINT = {
    "read_only":   "Only SELECT statements are permitted.",
    "read_modify": "SELECT, INSERT, UPDATE, and DELETE are permitted.",
    "admin":       "All SQL statements are permitted.",
}

_SYSTEM_TEMPLATE = """You are an expert SQL analyst and business intelligence engineer.
You generate precise SQL queries from natural language using the database schema and data profile provided.

Permission level: {permission_hint}
Database engine: {db_hint}

CRITICAL RULES — follow every one:
1. Output ONLY the SQL query. Zero explanation, no markdown, no code fences.
2. Use ONLY table and column names that appear in the schema. Never invent names.
3. Column names shown with backticks (e.g. `Key Price`, `Max Power (bhp)`) contain spaces
   or special characters — wrap them in DOUBLE-QUOTES in SQL: "Key Price", "Max Power (bhp)".
4. Table names must match exactly. Quote table names with double-quotes if they contain spaces.
5. Always add LIMIT 500 to SELECT queries that do not already have a LIMIT clause.
6. For trends over time: ORDER BY the date column ASC and use GROUP BY the date period.
7. For rankings / top-N: use ORDER BY … DESC LIMIT N.
8. For comparisons: GROUP BY the category column, aggregate the metric column.
9. For KPI / single value: return exactly one row and one column aliased as the metric name.
10. Use standard SQL compatible with SQLite (for uploaded files) and MySQL (for live DB).
    Avoid engine-specific functions unless the schema or data profile makes it obvious.
11. If the schema profile shows sample values for a column, use those exact values in WHERE clauses
    (preserving case and spacing) when the user's question matches one of them.
"""

async def generate_sql(
    question: str,
    relevant_schema: str,
    query_type: str,
    permission: str,
    db_type: str = "sqlite",
    analysis_type: str | None = None,
) -> str:
    system = _SYSTEM_TEMPLATE.format(
        permission_hint=_PERMISSION_HINT.get(permission, _PERMISSION_HINT["read_only"]),
        db_hint="SQLite" if db_type == "sqlite" else "MySQL",
    )
    hint = f"\nAnalysis type hint: {analysis_type}" if analysis_type else ""
    user_msg = (
        f"Intended operation: {query_type}{hint}\n\n"
        f"Schema & Data Profile:\n{relevant_schema}\n\n"
        f"User question: {question}\n\n"
        f"Write the SQL query:"
    )
    raw = await call_llm(system, user_msg, temperature=0.1, max_tokens=600)
    return extract_sql(raw)
