"""
SQL File Parser
---------------
Handles MySQL .sql dumps → in-memory SQLite.

Fixes:
  ✔ Backtick-quoted column names with spaces   `Key Price`, `Mileage (ARAI)`
  ✔ Auto-deduplicates truly duplicate columns  MaxPower → MaxPower, MaxPower_2
  ✔ Double-quoted string values in INSERT      "https://..." → 'https://...'
  ✔ \\N MySQL NULL markers
  ✔ ENGINE= / CHARSET= / COLLATE= stripped
"""

import re, sqlite3
from typing import Optional, Tuple


# ── Type map ────────────────────────────────────────────────────────────────

_INT  = {"TINYINT","SMALLINT","MEDIUMINT","INT","INTEGER","BIGINT",
         "BOOL","BOOLEAN","BIT","YEAR"}
_REAL = {"FLOAT","DOUBLE","DECIMAL","NUMERIC","REAL"}
_BLOB = {"TINYBLOB","BLOB","MEDIUMBLOB","LONGBLOB","BINARY","VARBINARY"}

def _to_sqlite_type(t: str) -> str:
    base = re.sub(r"\s*\([^)]*\)", "", t.strip().upper())
    base = re.sub(r"\bUNSIGNED\b", "", base).strip()
    if base in _INT:  return "INTEGER"
    if base in _REAL: return "REAL"
    if base in _BLOB: return "BLOB"
    return "TEXT"

def _sqlite_q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ── Column name extraction (handles spaces inside backticks) ─────────────────

def _col_name_rest(raw: str) -> Optional[Tuple[str, str]]:
    raw = raw.strip()
    m = re.match(r"`([^`]+)`\s*(.*)", raw, re.DOTALL)
    if m: return m.group(1), m.group(2).strip()
    m = re.match(r'"([^"]+)"\s*(.*)', raw, re.DOTALL)
    if m: return m.group(1), m.group(2).strip()
    m = re.match(r"(\w+)\s+(.*)", raw, re.DOTALL)
    if m: return m.group(1), m.group(2).strip()
    return None


# ── Paren helpers ────────────────────────────────────────────────────────────

def _outer_parens(text: str) -> Optional[Tuple[int,int]]:
    s = text.find("(")
    if s == -1: return None
    d = 0
    for i, c in enumerate(text[s:], s):
        if c == "(": d += 1
        elif c == ")":
            d -= 1
            if d == 0: return s, i
    return None

def _split_comma(text: str) -> list[str]:
    parts, buf, depth, in_q, qc = [], [], 0, False, ""
    i = 0
    while i < len(text):
        c = text[i]
        if in_q:
            buf.append(c)
            if c == "\\" and i+1 < len(text): i += 1; buf.append(text[i])
            elif c == qc: in_q = False
        elif c in ("'",'"',"`"): in_q, qc = True, c; buf.append(c)
        elif c == "(": depth += 1; buf.append(c)
        elif c == ")": depth -= 1; buf.append(c)
        elif c == "," and depth == 0: parts.append("".join(buf)); buf = []
        else: buf.append(c)
        i += 1
    if buf: parts.append("".join(buf))
    return parts


# ── CREATE TABLE parser ──────────────────────────────────────────────────────

def _parse_create_table(stmt: str, schema: dict) -> Optional[str]:
    nm = re.search(
        r"CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"(?:`([^`]+)`|\"([^\"]+)\"|(\w+))",
        stmt, re.IGNORECASE)
    if not nm: return None
    tname = nm.group(1) or nm.group(2) or nm.group(3)

    b = _outer_parens(stmt)
    if not b: return None
    body = stmt[b[0]+1:b[1]]

    sqlite_cols, schema_cols = [], []
    pk_set: set[str] = set()
    relationships: list[dict] = []

    for raw in _split_comma(body):
        raw = raw.strip()
        if not raw: continue
        up = raw.upper().lstrip()

        if re.match(r"^(KEY|INDEX|FULLTEXT|SPATIAL)\b", up): continue
        if re.match(r"^UNIQUE\s+(KEY|INDEX)\b", up): continue

        # PRIMARY KEY (col, …)
        pkm = re.match(r"^PRIMARY\s+KEY\s*\((.+)\)", raw, re.IGNORECASE)
        if pkm:
            for c in pkm.group(1).split(","):
                pk_set.add(re.sub(r"[`\"\s]","",c).lower())
            continue

        # FOREIGN KEY
        fkm = re.search(
            r"(?:CONSTRAINT\s+(?:`[^`]+`|\"[^\"]+\"|\w+)\s+)?"
            r"FOREIGN\s+KEY\s*\(\s*(?:`([^`]+)`|\"([^\"]+)\"|(\w+))\s*\)\s*"
            r"REFERENCES\s+(?:`([^`]+)`|\"([^\"]+)\"|(\w+))\s*"
            r"\(\s*(?:`([^`]+)`|\"([^\"]+)\"|(\w+))\s*\)",
            raw, re.IGNORECASE)
        if fkm:
            fc = fkm.group(1) or fkm.group(2) or fkm.group(3)
            rt = fkm.group(4) or fkm.group(5) or fkm.group(6)
            rc = fkm.group(7) or fkm.group(8) or fkm.group(9)
            if fc and rt and rc:
                relationships.append({"from":f"{tname}.{fc}","to":f"{rt}.{rc}"})
            continue

        # Column definition
        extracted = _col_name_rest(raw)
        if not extracted: continue
        col_name, rest = extracted

        tm = re.match(r"(\w+(?:\s*\([^)]*\))?)", rest)
        if not tm: continue
        orig_type = tm.group(1).strip()
        sq_type   = _to_sqlite_type(orig_type)

        up_rest   = rest.upper()
        is_pk     = bool(re.search(r"\bPRIMARY\s+KEY\b", up_rest))
        is_nn     = bool(re.search(r"\bNOT\s+NULL\b", up_rest))
        is_uq     = bool(re.search(r"\bUNIQUE\b", up_rest))

        def_cl = ""
        dm = re.search(r"\bDEFAULT\s+(?:('(?:[^'\\]|\\.)*')|([^\s,]+))", rest, re.IGNORECASE)
        if dm:
            v = dm.group(1) or dm.group(2)
            if v.upper() not in ("CURRENT_TIMESTAMP","NOW()"): def_cl = f" DEFAULT {v}"

        parts = [_sqlite_q(col_name), sq_type]
        if is_pk: parts.append("PRIMARY KEY")
        if is_nn and not is_pk: parts.append("NOT NULL")
        if is_uq and not is_pk: parts.append("UNIQUE")
        if def_cl: parts.append(def_cl.strip())

        sqlite_cols.append(" ".join(parts))
        schema_cols.append({"name":col_name,"type":orig_type,
                             "primary_key":is_pk,"nullable":not is_nn,"foreign_key":None})

    # Apply collected PKs
    for col in schema_cols:
        if col["name"].lower() in pk_set:
            col["primary_key"] = True

    # ── DEDUPLICATE column names (MaxPower → MaxPower, MaxPower_2) ────────
    seen: dict[str,int] = {}
    for i, col in enumerate(schema_cols):
        k = col["name"].lower()
        if k in seen:
            seen[k] += 1
            new = f"{col['name']}_{seen[k]}"
            old_q, new_q = _sqlite_q(col["name"]), _sqlite_q(new)
            sqlite_cols[i] = sqlite_cols[i].replace(old_q, new_q, 1)
            schema_cols[i] = {**col, "name": new}
        else:
            seen[k] = 1

    # Apply FK info
    for rel in relationships:
        _, fc = rel["from"].split(".",1)
        for col in schema_cols:
            if col["name"] == fc: col["foreign_key"] = rel["to"]

    if not sqlite_cols: return None
    sql = f'CREATE TABLE IF NOT EXISTS {_sqlite_q(tname)} (\n  ' + ',\n  '.join(sqlite_cols) + '\n)'
    schema["tables"][tname] = {"columns": schema_cols}
    schema["relationships"].extend(relationships)
    return sql


# ── INSERT cleaner ───────────────────────────────────────────────────────────

def _dq_to_sq(m: re.Match) -> str:
    content = m.group(1)
    if re.search(r"[/:@\s.\-,!?%+=]", content):
        return "'" + content.replace("'","''") + "'"
    return m.group(0)

def _clean_insert(stmt: str) -> str:
    stmt = re.sub(r"\bINSERT\s+IGNORE\s+INTO\b","INSERT OR IGNORE INTO",stmt,flags=re.IGNORECASE)
    stmt = re.sub(r"\s+ON\s+DUPLICATE\s+KEY\s+UPDATE\s+.*$","",stmt,flags=re.IGNORECASE|re.DOTALL)
    stmt = re.sub(r"(?<![\\]),\s*\\N\s*(?=[,)])",", NULL",stmt)
    stmt = re.sub(r"\(\\N","(NULL",stmt)
    stmt = re.sub(r"\bNOW\(\)","datetime('now')",stmt,flags=re.IGNORECASE)
    stmt = re.sub(r"\bCURRENT_TIMESTAMP\b","datetime('now')",stmt,flags=re.IGNORECASE)
    stmt = re.sub(r'"([^"]*)"',_dq_to_sq,stmt)
    return stmt.strip()


# ── Implicit FK detection ────────────────────────────────────────────────────

def _implicit_fks(schema: dict) -> None:
    tables  = schema["tables"]
    known   = {r["from"] for r in schema.get("relationships",[])}
    for tname, tinfo in tables.items():
        for col in tinfo["columns"]:
            full = f"{tname}.{col['name']}"
            if full in known or col["primary_key"]: continue
            if not col["name"].lower().endswith("_id"): continue
            base = col["name"].lower()[:-3]
            for cand in (base, base+"s", base+"es"):
                if cand in tables:
                    ref_pk = next((c["name"] for c in tables[cand]["columns"] if c["primary_key"]), col["name"])
                    rel = {"from":full,"to":f"{cand}.{ref_pk}","implicit":True}
                    schema["relationships"].append(rel)
                    col["foreign_key"] = rel["to"]
                    known.add(full)
                    break


# ── Statement splitter ───────────────────────────────────────────────────────

def _split_stmts(sql: str) -> list[str]:
    stmts, buf, depth, in_q, qc = [], [], 0, False, ""
    i = 0
    while i < len(sql):
        c = sql[i]
        if in_q:
            buf.append(c)
            if c == "\\" and i+1 < len(sql): i+=1; buf.append(sql[i])
            elif c == qc: in_q = False
        elif c in ("'",'"'): in_q, qc = True, c; buf.append(c)
        elif c == "(": depth+=1; buf.append(c)
        elif c == ")": depth-=1; buf.append(c)
        elif c == ";" and depth == 0:
            s = "".join(buf).strip()
            if s: stmts.append(s)
            buf = []
        else: buf.append(c)
        i += 1
    if rem := "".join(buf).strip(): stmts.append(rem)
    return stmts


# ── Main entry ───────────────────────────────────────────────────────────────

def parse_sql_file(content: str) -> Tuple[dict, sqlite3.Connection]:
    schema: dict = {"tables":{},"relationships":[]}

    content = re.sub(r"/\*.*?\*/", " ", content, flags=re.DOTALL)
    content = re.sub(r"--[^\n]*","",content)
    content = re.sub(r"#[^\n]*","",content)

    ddl, dml = [], []
    for stmt in _split_stmts(content):
        stmt = stmt.strip()
        if not stmt: continue
        up = stmt.upper().lstrip()
        if re.match(r"CREATE\s+(?:TEMPORARY\s+)?TABLE\b", up):
            r = _parse_create_table(stmt, schema)
            if r: ddl.append(r)
        elif re.match(r"INSERT\s+(?:IGNORE\s+)?INTO\b", up):
            c = _clean_insert(stmt)
            if c: dml.append(c)

    _implicit_fks(schema)

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row

    ok_ddl = 0
    for d in ddl:
        try: conn.execute(d); ok_ddl += 1
        except sqlite3.Error as e:
            nm = re.search(r'TABLE IF NOT EXISTS "([^"]+)"', d)
            print(f"[sql_parser] DDL skip ({nm.group(1) if nm else '?'}): {e}")
    conn.commit()

    ok_dml = err_dml = 0
    for d in dml:
        try: conn.execute(d); ok_dml += 1
        except sqlite3.Error: err_dml += 1
    conn.commit()

    print(f"[sql_parser] {ok_ddl} table(s) | {ok_dml} rows loaded | {err_dml} rows skipped")
    return schema, conn
