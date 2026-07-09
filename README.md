# DB Copilot — Business Analyst AI

> Query **any** database or data file in plain English.  
> SQL files · Excel (.xlsx) · CSV · Live MySQL — all in one tool.

---

## What it does

Upload your data and ask questions like:
- *"Show me monthly revenue trend for 2024"*
- *"Which product category has the highest average order value?"*
- *"Top 5 customers by total spend"*
- *"Compare sales between North and South regions"*

The 6-agent AI pipeline generates SQL, validates it, runs it, and gives you a chart or table plus a plain-English business insight.

![Universal Agentic Data Copilot](/Screenshot%202026-07-09%20102515.png)
---

## Quick Start

```bash
# 1. Install
pip install -r requirements.txt

# 2. Configure
cp .env.example .env
# → edit .env and set GROQ_API_KEY=gsk_...

# 3. Run
python run.py
# Opens at http://localhost:8000
```

---

## Supported Input Formats

| Format | How it works |
|--------|-------------|
| `.sql` (MySQL dump) | Parsed directly — no MySQL needed. Loads into in-memory SQLite. Multiple files merge automatically. |
| `.xlsx` / `.xlsm` | Each sheet becomes a queryable table. Column types auto-detected. |
| `.csv` | Delimiter auto-detected (comma, semicolon, tab). Encoding auto-detected. |
| Live MySQL | Connect with host/port/user/password. Schema extracted from INFORMATION_SCHEMA. |

---

## Agent Pipeline

```
User Question
     │
     ▼
[1] Intent Agent        → Classifies query type, identifies tables, detects chart need
     │
     ▼
[2] SQL Generator       → Generates SQL using rich schema + data profile as context
     │                    (column values, numeric ranges, row counts are all included)
     ▼
[3] Safety Agent        → Enforces permission level — no LLM, pure logic, instant
     │
     ▼
[4] Validator Agent     → Checks table/column names + runs EXPLAIN to catch errors
     │                    Self-corrects up to 2 times via LLM if validation fails
     ▼
[5] Execution Agent     → Runs SQL, detects chart opportunity (GROUP BY + aggregate)
     │
     ▼
[6] Insight Agent       → Writes 2–4 sentence plain-English business insight
```
![Universal Agentic Data Copilot](/Screenshot%202026-07-09%20102832.png)
---

## Permission Levels

| Level | Allowed operations | Notes |
|-------|--------------------|-------|
| 🔒 Read Only | SELECT | Safe for exploration |
| ✏️ Read + Modify | SELECT, INSERT, UPDATE, DELETE | Prompts confirmation before DELETE/UPDATE |
| ⚡ Full Admin | All + DROP, ALTER, TRUNCATE | Extra confirmation required |

---

## Project Structure

```
db_copilot/
├── run.py                         # ← start here
├── requirements.txt
├── .env.example
│
├── backend/
│   ├── main.py                    # FastAPI app — all routes
│   ├── config.py                  # Settings from .env
│   ├── models.py                  # Pydantic request/response models
│   │
│   ├── parsers/
│   │   ├── sql_file_parser.py     # MySQL dump → SQLite
│   │   │                          #   ✔ multi-word column names (`Key Price`)
│   │   │                          #   ✔ auto-deduplicates duplicate columns
│   │   │                          #   ✔ fixes double-quoted string values
│   │   ├── excel_csv_parser.py    # Excel / CSV → SQLite
│   │   │                          #   ✔ auto type detection (INTEGER/REAL/TEXT)
│   │   │                          #   ✔ multi-sheet Excel support
│   │   │                          #   ✔ delimiter & encoding auto-detection
│   │   └── db_connector.py        # Live MySQL connection + schema extraction
│   │
│   └── agents/
│       ├── llm_client.py          # Groq API wrapper
│       ├── schema_agent.py        # Rich schema summary (row counts, value distributions)
│       ├── intent_agent.py        # NL → intent JSON + starter question generation
│       ├── sql_generator.py       # Intent + schema → SQL
│       ├── safety_agent.py        # Permission enforcement (no LLM)
│       ├── validator_agent.py     # SQL validation + self-correction
│       └── execution_agent.py     # DB execution + chart detection
│
└── frontend/
    └── index.html                 # Single-page app
                                   #   ✔ SQL / Excel-CSV / MySQL tabs
                                   #   ✔ Drag & drop for all file types
                                   #   ✔ Schema explorer sidebar
                                   #   ✔ Agent trace badges
                                   #   ✔ KPI cards, tables, Chart.js charts
                                   #   ✔ CSV export
                                   #   ✔ AI-generated starter questions
```

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/upload-schema` | Upload `.sql` file(s) |
| `POST` | `/add-file/{sid}` | Merge additional `.sql` file into session |
| `POST` | `/upload-data` | Upload `.xlsx` or `.csv` |
| `POST` | `/connect-db` | Connect live MySQL |
| `GET`  | `/schema/{sid}` | Get session schema |
| `GET`  | `/suggestions/{sid}` | Get 5 AI-generated starter questions |
| `POST` | `/query` | Run natural-language query |

---

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GROQ_API_KEY` | ✅ | — | Groq API key |
| `GROQ_MODEL` | No | `llama-3.3-70b-versatile` | LLM model name |
| `MYSQL_HOST` | MySQL mode | `localhost` | DB host |
| `MYSQL_PORT` | MySQL mode | `3306` | DB port |
| `MYSQL_USER` | MySQL mode | `root` | DB user |
| `MYSQL_PASSWORD` | MySQL mode | — | DB password |
| `MYSQL_DATABASE` | MySQL mode | — | Database name |

---

## Known Limitations

- Sessions are in-memory — they reset when the server restarts.
- SQLite is used for file-mode queries — MySQL-specific functions (e.g. `DATE_FORMAT`) may not work.
- Very large files (>100k rows) are capped at 100k rows per sheet for performance.
- Self-correction requires a valid `GROQ_API_KEY` — without it, validation errors are returned as-is.
