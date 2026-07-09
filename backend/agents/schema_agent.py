"""
Schema Agent
------------
Builds two kinds of schema summaries:
  1. build_schema_summary()   — compact for quick reference
  2. build_rich_schema_summary() — includes row counts, sample values,
       numeric ranges, and date spans. This is the "system prompt" context
       that makes DB Copilot work as a real Business Analyst tool.
"""

import re, sqlite3
from typing import Optional


def _q(name: str) -> str:
    """Backtick-quote column names that need it (spaces, parens, etc.)."""
    return f"`{name}`" if re.search(r"[\s()\-/]", name) else name


# ── Basic schema summary ─────────────────────────────────────────────────────

def build_schema_summary(schema: dict) -> str:
    tables = schema.get("tables", {})
    rels   = schema.get("relationships", [])
    lines  = []
    for tname, tinfo in tables.items():
        lines.append(f"Table: {tname}")
        for col in tinfo.get("columns", []):
            flags = []
            if col.get("primary_key"):   flags.append("PK")
            if col.get("foreign_key"):   flags.append(f"FK → {col['foreign_key']}")
            if not col.get("nullable") and not col.get("primary_key"): flags.append("NOT NULL")
            fs = f"  [{', '.join(flags)}]" if flags else ""
            lines.append(f"  - {_q(col['name'])} ({col['type']}){fs}")
        lines.append("")
    if rels:
        lines.append("Relationships:")
        for r in rels:
            lines.append(f"  {r['from']} → {r['to']}" + (" (inferred)" if r.get("implicit") else ""))
    return "\n".join(lines).strip()


# ── Rich schema summary (with data statistics) ───────────────────────────────

def _sqlite_q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'

def _col_stats(conn: sqlite3.Connection, table: str, col: dict) -> str:
    """Return a short stats string for one column."""
    cname = _sqlite_q(col["name"])
    tname = _sqlite_q(table)
    ctype = col["type"].upper()

    try:
        is_numeric = any(t in ctype for t in ("INT","REAL","FLOAT","DOUBLE","DECIMAL","NUMERIC"))
        is_text    = not is_numeric

        if is_numeric:
            cur = conn.execute(
                f'SELECT MIN({cname}), MAX({cname}), ROUND(AVG({cname}),2), '
                f'COUNT(DISTINCT {cname}) FROM {tname} WHERE {cname} IS NOT NULL')
            row = cur.fetchone()
            if row and row[0] is not None:
                return f"range {row[0]}–{row[1]}, avg {row[2]}, {row[3]} unique"
        else:
            cur = conn.execute(
                f'SELECT COUNT(DISTINCT {cname}) FROM {tname} WHERE {cname} IS NOT NULL')
            n_unique = cur.fetchone()[0]
            if n_unique == 0:
                return "all NULL"
            if n_unique <= 20:
                cur2 = conn.execute(
                    f'SELECT DISTINCT {cname} FROM {tname} '
                    f'WHERE {cname} IS NOT NULL ORDER BY {cname} LIMIT 15')
                vals = [str(r[0]) for r in cur2.fetchall()]
                return f"{n_unique} values: [{', '.join(vals)}]"
            else:
                return f"{n_unique} unique values"
    except Exception:
        pass
    return ""


def build_rich_schema_summary(
    schema: dict,
    conn: Optional[sqlite3.Connection] = None,
    max_stat_tables: int = 10,
) -> str:
    """
    Full business-analyst context string passed as the system prompt to the LLM.
    Includes: row counts, categorical distributions, numeric ranges, date spans.
    """
    tables = schema.get("tables", {})
    rels   = schema.get("relationships", [])
    lines  = ["=== DATABASE SCHEMA & DATA PROFILE ===", ""]

    for tname, tinfo in tables.items():
        # Row count
        row_count_str = ""
        if conn:
            try:
                cur = conn.execute(f'SELECT COUNT(*) FROM {_sqlite_q(tname)}')
                cnt = cur.fetchone()[0]
                row_count_str = f"  ({cnt:,} rows)"
            except Exception:
                pass

        lines.append(f"Table: {tname}{row_count_str}")

        for col in tinfo.get("columns", []):
            flags = []
            if col.get("primary_key"):  flags.append("PK")
            if col.get("foreign_key"):  flags.append(f"FK→{col['foreign_key']}")
            if not col.get("nullable") and not col.get("primary_key"): flags.append("NOT NULL")
            fs = f" [{', '.join(flags)}]" if flags else ""

            stats = ""
            if conn and len(tables) <= max_stat_tables:
                s = _col_stats(conn, tname, col)
                if s: stats = f"  ← {s}"

            lines.append(f"  {_q(col['name'])} ({col['type']}){fs}{stats}")

        lines.append("")

    if rels:
        lines.append("Relationships:")
        for r in rels:
            lines.append(f"  {r['from']} → {r['to']}" + (" (inferred)" if r.get("implicit") else ""))
        lines.append("")

    return "\n".join(lines).strip()


# ── Relevant-tables filter ────────────────────────────────────────────────────

def get_relevant_schema(
    schema: dict,
    table_names: list[str],
    conn: Optional[sqlite3.Connection] = None,
) -> str:
    if not table_names:
        return build_rich_schema_summary(schema, conn)

    tables   = schema.get("tables", {})
    rels     = schema.get("relationships", [])
    low_map  = {k.lower(): k for k in tables}
    needed   = {t.lower() for t in table_names if t.lower() in low_map}

    for rel in rels:
        ft = rel["from"].split(".")[0].lower()
        tt = rel["to"].split(".")[0].lower()
        if ft in needed: needed.add(tt)
        if tt in needed: needed.add(ft)

    filtered: dict = {"tables": {}, "relationships": []}
    for tl in needed:
        orig = low_map.get(tl)
        if orig: filtered["tables"][orig] = tables[orig]
    for rel in rels:
        ft = rel["from"].split(".")[0].lower()
        tt = rel["to"].split(".")[0].lower()
        if ft in needed and tt in needed:
            filtered["relationships"].append(rel)

    return build_rich_schema_summary(filtered, conn)
