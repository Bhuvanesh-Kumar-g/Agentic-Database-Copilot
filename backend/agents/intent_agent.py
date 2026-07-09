"""
Intent Agent
------------
Classifies the user's question and extracts structured intent.
Business-analyst aware: detects trend, comparison, distribution, top-N queries.
"""
from backend.agents.llm_client import call_llm, extract_json

_SYSTEM = """You are a business intelligence intent classifier.
Given a database schema profile and a user question, return ONLY a valid JSON object with:
  query_type     : SELECT | INSERT | UPDATE | DELETE | SCHEMA | UNKNOWN
  relevant_tables: list of table names from the schema needed to answer
  output_format  : "table" | "chart" | "message" | "kpi"
  chart_type     : "bar" | "pie" | "line" | "scatter" | null
  analysis_type  : "trend" | "comparison" | "distribution" | "top_n" | "detail" | "summary" | null

Rules:
- output_format="chart" when the question asks for trends, comparisons across groups,
  distributions, counts per category, totals by period, market share, rankings.
- output_format="kpi"   for single-number questions: "total revenue", "how many orders", "average price".
- output_format="message" for INSERT/UPDATE/DELETE/schema questions.
- output_format="table" for all other SELECT questions.
- chart_type="line"  for time-series / trend questions.
- chart_type="pie"   for proportions / market-share (≤8 categories expected).
- chart_type="bar"   for comparisons across categories.
- chart_type="scatter" for correlation questions.
- analysis_type hints: "trend"=over time, "comparison"=A vs B, "distribution"=spread/histogram,
  "top_n"=top/bottom N, "detail"=specific record lookup, "summary"=aggregate overview.
- Only list tables that actually exist in the schema.
- Return NOTHING except the JSON object.
"""

async def classify_intent(question: str, schema_summary: str) -> dict:
    user_msg = f"Schema:\n{schema_summary}\n\nUser question: {question}"
    try:
        raw    = await call_llm(_SYSTEM, user_msg, temperature=0.0, max_tokens=300)
        intent = extract_json(raw)
        intent.setdefault("query_type",      "SELECT")
        intent.setdefault("relevant_tables", [])
        intent.setdefault("output_format",   "table")
        intent.setdefault("chart_type",      None)
        intent.setdefault("analysis_type",   None)
        return intent
    except Exception as exc:
        print(f"[intent] fallback: {exc}")
        return {"query_type":"SELECT","relevant_tables":[],
                "output_format":"table","chart_type":None,"analysis_type":None}


# ── Auto-suggest starter questions from schema ────────────────────────────────

_SUGGEST_SYSTEM = """You are a business analyst assistant.
Given this database schema profile, generate exactly 5 insightful starter questions
a business analyst would want to ask — covering trends, top performers, distributions,
and summaries. Return ONLY a JSON array of 5 question strings. No other text."""

async def generate_suggestions(schema_summary: str) -> list[str]:
    try:
        raw  = await call_llm(_SUGGEST_SYSTEM, f"Schema:\n{schema_summary}",
                              temperature=0.4, max_tokens=400)
        import json, re
        m = re.search(r"\[[\s\S]+\]", raw)
        if m: return json.loads(m.group())[:5]
    except Exception as exc:
        print(f"[intent] suggestions failed: {exc}")
    return []
