import pymysql, pymysql.cursors
from typing import Any


def _conn(cfg: dict):
    return pymysql.connect(
        host=cfg["host"], port=int(cfg["port"]),
        user=cfg["user"], password=cfg["password"],
        database=cfg["database"], charset="utf8mb4",
        connect_timeout=10, cursorclass=pymysql.cursors.DictCursor)

def test_connection(cfg: dict) -> None:
    c = _conn(cfg); c.close()

def extract_mysql_schema(cfg: dict) -> dict:
    schema: dict = {"tables": {}, "relationships": []}
    db = cfg["database"]
    c = _conn(cfg)
    try:
        with c.cursor() as cur:
            cur.execute("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                        "WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (db,))
            tables = [r["TABLE_NAME"] for r in cur.fetchall()]
            for t in tables:
                cur.execute("SELECT COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,COLUMN_KEY "
                            "FROM INFORMATION_SCHEMA.COLUMNS "
                            "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION", (db,t))
                schema["tables"][t] = {"columns":[
                    {"name":r["COLUMN_NAME"],"type":r["COLUMN_TYPE"].upper(),
                     "primary_key":r["COLUMN_KEY"]=="PRI",
                     "nullable":r["IS_NULLABLE"]=="YES","foreign_key":None}
                    for r in cur.fetchall()]}
            cur.execute("SELECT TABLE_NAME,COLUMN_NAME,REFERENCED_TABLE_NAME,REFERENCED_COLUMN_NAME "
                        "FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE "
                        "WHERE TABLE_SCHEMA=%s AND REFERENCED_TABLE_NAME IS NOT NULL", (db,))
            for r in cur.fetchall():
                rel = {"from":f"{r['TABLE_NAME']}.{r['COLUMN_NAME']}",
                       "to":f"{r['REFERENCED_TABLE_NAME']}.{r['REFERENCED_COLUMN_NAME']}"}
                schema["relationships"].append(rel)
                for col in schema["tables"].get(r["TABLE_NAME"],{}).get("columns",[]):
                    if col["name"] == r["COLUMN_NAME"]: col["foreign_key"] = rel["to"]
    finally:
        c.close()
    return schema

def _safe(v: Any) -> Any:
    import datetime, decimal
    if isinstance(v,(datetime.date,datetime.datetime,datetime.time)): return str(v)
    if isinstance(v,decimal.Decimal): return float(v)
    if isinstance(v,bytes): return v.decode("utf-8",errors="replace")
    return v

def execute_mysql_query(cfg: dict, sql: str) -> dict:
    c = _conn(cfg)
    try:
        with c.cursor() as cur:
            cur.execute(sql)
            if cur.description:
                raw = cur.fetchmany(500)
                cols = [d[0] for d in cur.description]
                return {"rows":[{k:_safe(v) for k,v in row.items()} for row in raw],
                        "columns":cols,"row_count":len(raw)}
            c.commit()
            return {"rows":[],"columns":[],"row_count":cur.rowcount,"affected":cur.rowcount}
    finally:
        c.close()
