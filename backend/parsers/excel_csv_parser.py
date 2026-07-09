"""
Excel / CSV Parser
------------------
Supports: .xlsx, .xls, .xlsm, .csv
Each sheet (Excel) or file (CSV) → one SQLite table.
Auto-detects column types: INTEGER, REAL, DATE, TEXT.
Column names with spaces are preserved and double-quoted in SQLite.
"""

import re, csv, io, sqlite3
from typing import Any, Tuple
from datetime import datetime, date


MAX_ROWS    = 100_000   # safety cap per sheet
TYPE_SAMPLE = 200       # rows to inspect for type inference


# ── Helpers ──────────────────────────────────────────────────────────────────

def _sqlite_q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


_DATE_FMTS = [
    "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y",
    "%Y/%m/%d", "%d-%b-%Y", "%B %d, %Y", "%Y-%m-%dT%H:%M:%S",
]

def _looks_like_date(val: str) -> bool:
    for fmt in _DATE_FMTS:
        try:
            datetime.strptime(val.strip(), fmt)
            return True
        except ValueError:
            pass
    return False


def _infer_type(values: list[Any]) -> str:
    """Infer the best SQLite type from a sample of raw values."""
    non_null = [v for v in values if v is not None and str(v).strip() not in ("", "NULL", "N/A", "n/a", "-")]
    if not non_null:
        return "TEXT"

    sample = non_null[:TYPE_SAMPLE]

    # Integer?
    try:
        converted = [int(str(v).replace(",","").strip()) for v in sample]
        floats    = [float(str(v).replace(",","").strip()) for v in sample]
        if all(c == f for c, f in zip(converted, floats)):
            return "INTEGER"
    except (ValueError, TypeError):
        pass

    # Float / numeric?
    try:
        [float(str(v).replace(",","").strip()) for v in sample]
        return "REAL"
    except (ValueError, TypeError):
        pass

    # Date?
    if all(_looks_like_date(str(v)) for v in sample[:20]):
        return "TEXT"   # store dates as TEXT (ISO) — portable

    return "TEXT"


def _clean_val(v: Any) -> Any:
    """Normalise a raw cell value for SQLite insertion."""
    if v is None:
        return None
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        import math
        return None if math.isnan(v) else v
    sv = str(v).strip()
    if sv in ("", "NULL", "N/A", "n/a", "-", "nan", "NaN"):
        return None
    return sv


def _sanitise_headers(raw_headers: list[Any]) -> list[str]:
    """
    Deduplicate and fill in empty header names.
    Keeps original casing and spaces (SQLite handles them with quoting).
    """
    seen: dict[str, int] = {}
    result: list[str] = []
    for i, h in enumerate(raw_headers):
        name = str(h).strip() if h is not None else ""
        if not name:
            name = f"Column_{i+1}"
        key = name.lower()
        if key in seen:
            seen[key] += 1
            name = f"{name}_{seen[key]}"
        else:
            seen[key] = 1
        result.append(name)
    return result


def _table_name_from(sheet_name: str) -> str:
    """Make a safe-ish table name from a sheet / file name."""
    # keep letters, digits, spaces, underscores, hyphens
    name = re.sub(r"[^\w\s\-]", "_", sheet_name).strip()
    return name or "sheet"


def _load_sheet(
    conn: sqlite3.Connection,
    schema: dict,
    table_name: str,
    headers: list[str],
    rows: list[list[Any]],
    source_label: str,
) -> None:
    """Create SQLite table, infer types, insert rows, populate schema dict."""
    if not rows:
        # DDL-only (schema from headers, no data)
        col_types = ["TEXT"] * len(headers)
    else:
        col_types = [_infer_type([r[i] if i < len(r) else None for r in rows[:TYPE_SAMPLE]])
                     for i in range(len(headers))]

    # Build CREATE TABLE
    col_defs = [f'{_sqlite_q(h)} {t}' for h, t in zip(headers, col_types)]
    ddl = f'CREATE TABLE IF NOT EXISTS {_sqlite_q(table_name)} (\n  ' + ',\n  '.join(col_defs) + '\n)'
    try:
        conn.execute(ddl)
        conn.commit()
    except sqlite3.Error as e:
        print(f"[excel_csv] DDL error ({table_name}): {e}")
        return

    # Insert rows
    placeholders = ", ".join(["?"] * len(headers))
    col_names    = ", ".join(_sqlite_q(h) for h in headers)
    insert_sql   = f'INSERT INTO {_sqlite_q(table_name)} ({col_names}) VALUES ({placeholders})'
    ok = err = 0
    for row in rows[:MAX_ROWS]:
        vals = [_clean_val(row[i] if i < len(row) else None) for i in range(len(headers))]
        try:
            conn.execute(insert_sql, vals)
            ok += 1
        except sqlite3.Error:
            err += 1
    conn.commit()
    print(f"[excel_csv] {table_name}: {ok} rows loaded, {err} skipped  [{source_label}]")

    # Schema entry
    schema["tables"][table_name] = {
        "columns": [
            {"name": h, "type": t, "primary_key": False, "nullable": True, "foreign_key": None}
            for h, t in zip(headers, col_types)
        ]
    }


# ── Excel ────────────────────────────────────────────────────────────────────

def _parse_excel(content: bytes, filename: str) -> Tuple[dict, sqlite3.Connection]:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    schema: dict = {"tables": {}, "relationships": []}
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        all_rows = list(ws.iter_rows(values_only=True))
        if not all_rows:
            continue

        # Skip completely empty sheets
        if all(all(v is None for v in row) for row in all_rows[:5]):
            continue

        headers = _sanitise_headers(list(all_rows[0]))
        data    = [list(r) for r in all_rows[1:] if any(v is not None for v in r)]
        tname   = _table_name_from(sheet_name)

        _load_sheet(conn, schema, tname, headers, data, f"{filename}/{sheet_name}")

    wb.close()
    return schema, conn


# ── CSV ──────────────────────────────────────────────────────────────────────

def _parse_csv(content: bytes, filename: str) -> Tuple[dict, sqlite3.Connection]:
    # Detect encoding
    try:
        import chardet
        enc = chardet.detect(content[:32_768]).get("encoding") or "utf-8"
    except Exception:
        enc = "utf-8"

    try:
        text = content.decode(enc)
    except (UnicodeDecodeError, LookupError):
        text = content.decode("latin-1")

    # Remove BOM
    text = text.lstrip("\ufeff")

    # Detect dialect
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(io.StringIO(text), dialect)
    all_rows = list(reader)
    if not all_rows:
        schema: dict = {"tables": {}, "relationships": []}
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return schema, conn

    headers  = _sanitise_headers(all_rows[0])
    data     = [r for r in all_rows[1:] if any(v.strip() for v in r)]
    tname    = _table_name_from(filename.rsplit(".", 1)[0])

    schema = {"tables": {}, "relationships": []}
    conn   = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory   = sqlite3.Row
    _load_sheet(conn, schema, tname, headers, data, filename)

    return schema, conn


# ── Public entry point ────────────────────────────────────────────────────────

def parse_excel_csv(content: bytes, filename: str) -> Tuple[dict, sqlite3.Connection]:
    """
    Parse an Excel or CSV file.
    Returns (schema_dict, sqlite_connection).
    """
    ext = filename.lower().rsplit(".", 1)[-1]
    if ext in ("xlsx", "xlsm", "xls"):
        return _parse_excel(content, filename)
    elif ext == "csv":
        return _parse_csv(content, filename)
    else:
        raise ValueError(f"Unsupported file type: .{ext}  (accepted: .xlsx, .csv)")
