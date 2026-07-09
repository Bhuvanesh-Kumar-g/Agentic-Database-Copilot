#!/usr/bin/env python3
"""
DB Copilot launcher
-------------------
Run:  python run.py
Then open:  http://localhost:8000
"""
import sys, subprocess, pathlib


def main():
    ENV = pathlib.Path(".env")
    if not ENV.exists():
        import shutil
        ex = pathlib.Path(".env.example")
        if ex.exists():
            shutil.copy(ex, ENV)
            print("Created .env from .env.example — add your GROQ_API_KEY before querying.")
        else:
            print("Warning: no .env file found. Create one with GROQ_API_KEY=gsk_...")

    try:
        import uvicorn
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])
        import uvicorn

    print("\n DB Copilot v2.0  —  http://localhost:8000\n")
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)


# ── REQUIRED on Windows: multiprocessing uses 'spawn', not 'fork' ────────────
if __name__ == "__main__":
    main()
