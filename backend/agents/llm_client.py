import re, json, httpx
from backend.config import settings

_URL = "https://api.groq.com/openai/v1/chat/completions"

async def call_llm(system: str, user: str, temperature: float = 0.1, max_tokens: int = 1024) -> str:
    if not settings.GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY is not set in your .env file.")
    payload = {"model": settings.GROQ_MODEL,
                "messages":[{"role":"system","content":system},{"role":"user","content":user}],
                "temperature":temperature,"max_tokens":max_tokens}
    headers = {"Authorization":f"Bearer {settings.GROQ_API_KEY}","Content-Type":"application/json"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(_URL, json=payload, headers=headers)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()

def extract_sql(text: str) -> str:
    m = re.search(r"```(?:sql)?\s*([\s\S]+?)\s*```", text, re.IGNORECASE)
    if m: return m.group(1).strip()
    text = re.sub(r"^```(?:sql)?","",text.strip(),flags=re.IGNORECASE)
    return re.sub(r"```$","",text.strip()).strip()

def extract_json(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*([\s\S]+?)\s*```", text, re.IGNORECASE)
    if m: text = m.group(1)
    obj = re.search(r"\{[\s\S]+\}", text.strip())
    return json.loads(obj.group() if obj else text.strip())
