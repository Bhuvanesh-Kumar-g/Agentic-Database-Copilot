"""
Execution Agent
---------------
Runs validated SQL against SQLite or MySQL.
Detects chart opportunities, builds Chart.js payload, handles KPI output.
"""
import re, sqlite3
from typing import Any

def _safe(v: Any) -> Any:
    import datetime, decimal, math
    if isinstance(v, (datetime.date, datetime.datetime, datetime.time)): return str(v)
    if isinstance(v, decimal.Decimal): return float(v)
    if isinstance(v, bytes): return v.decode("utf-8", errors="replace")
    if isinstance(v, float) and math.isnan(v): return None
    return v

def _exec_sqlite(conn: sqlite3.Connection, sql: str) -> dict:
    cur = conn.execute(sql)
    if cur.description:
        cols = [d[0] for d in cur.description]
        rows = [{c: _safe(v) for c, v in zip(cols, r)} for r in cur.fetchmany(500)]
        return {"rows": rows, "columns": cols, "row_count": len(rows)}
    conn.commit()
    return {"rows":[],"columns":[],"row_count":cur.rowcount,"affected":cur.rowcount}

def _exec_mysql(cfg: dict, sql: str) -> dict:
    from backend.parsers.db_connector import execute_mysql_query
    return execute_mysql_query(cfg, sql)

_PALETTE = ["#4B8FFF","#34D399","#FBBF24","#F87171","#A78BFA",
            "#FB923C","#38BDF8","#F472B6","#4ADE80","#FDE68A",
            "#6EE7B7","#FCA5A5","#93C5FD","#DDD6FE","#FCD34D"]

def _build_chart(rows: list[dict], cols: list[str], chart_type: str | None) -> dict | None:
    if not rows or len(cols) < 2: return None
    num_cols = [c for c in cols[1:] if all(isinstance(r.get(c),(int,float)) and r.get(c) is not None for r in rows)]
    if not num_cols: return None
    label_col = cols[0]
    labels    = [str(r.get(label_col,"")) for r in rows]
    if not chart_type:
        chart_type = "pie" if len(rows) <= 6 and len(num_cols) == 1 else "bar"
    datasets = [{"label":c,"data":[r.get(c) for r in rows],
                 "backgroundColor":_PALETTE[i % len(_PALETTE)],
                 "borderColor":_PALETTE[i % len(_PALETTE)],"borderWidth":1}
                for i,c in enumerate(num_cols)]
    return {"type":chart_type,"labels":labels,"datasets":datasets}

def _is_chartable(sql: str, fmt: str) -> bool:
    if fmt == "chart": return True
    up = sql.upper()
    return bool(re.search(r"\bGROUP\s+BY\b",up)) and bool(re.search(r"\b(COUNT|SUM|AVG|MIN|MAX)\s*\(",up))

def _is_kpi(rows: list, cols: list, fmt: str) -> bool:
    return fmt == "kpi" or (len(rows) == 1 and len(cols) == 1)

async def execute_query(sql: str, db_type: str, conn_or_cfg,
                        chart_type: str | None = None, output_format: str = "table") -> dict:
    if db_type == "sqlite":
        result = _exec_sqlite(conn_or_cfg, sql)
    else:
        result = _exec_mysql(conn_or_cfg, sql)

    rows, cols = result.get("rows",[]), result.get("columns",[])
    chart_data, resolved_fmt = None, output_format

    if rows and _is_kpi(rows, cols, output_format):
        resolved_fmt = "kpi"
    elif rows and _is_chartable(sql, output_format):
        chart_data = _build_chart(rows, cols, chart_type)
        if chart_data: resolved_fmt = "chart"
    if not rows and "affected" in result:
        resolved_fmt = "message"

    result["chart_data"]    = chart_data
    result["output_format"] = resolved_fmt
    return result
