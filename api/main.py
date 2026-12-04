import os
import sys
from pathlib import Path

import psycopg
import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# Let Python find our folders: config/ and src/
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from config.companies import COMPANIES, START_YEAR, END_YEAR  # noqa: E402
from ask import build_context, get_numbers, SYSTEM_PROMPT, OLLAMA_URL, OLLAMA_MODEL  # noqa: E402

load_dotenv(PROJECT_ROOT / ".env")
DATABASE_URL = os.getenv("DATABASE_URL")

app = FastAPI(title="MarketLens API")


@app.get("/")
def home():
    """Open the website when someone visits the main link."""
    return RedirectResponse(url="/app/site.html")


@app.get("/companies")
def list_companies():
    """All our companies: ticker and name."""
    return [{"ticker": t, "name": c["name"]} for t, c in COMPANIES.items()]


@app.get("/companies/{ticker}")
def get_company(ticker: str):
    """One company. Example: /companies/AAPL"""
    ticker = ticker.upper()
    if ticker not in COMPANIES:
        raise HTTPException(status_code=404, detail=f"No company with ticker {ticker}")
    return {"ticker": ticker, **COMPANIES[ticker]}


# ---------- The chatbot door ----------

class Question(BaseModel):
    """The shape of the request: {"question": "..."}"""
    question: str


def ask_llm_text(question, context):
    """Same as ask_llm() in ask.py, but it RETURNS the answer instead of printing it."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"CONTEXT:\n{context}\n\nQUESTION: {question}\n\n"
            "Remember: quote the exact numbers from FINANCIAL NUMBERS, use Item 1A for risks, "
            "and cite a source in brackets after each fact."
        )},
    ]
    body = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,  # wait for the whole answer, then send it back in one piece
        "options": {"temperature": 0.1},
    }
    try:
        response = requests.post(OLLAMA_URL, json=body, timeout=300)
    except requests.exceptions.ConnectionError:
        raise HTTPException(status_code=503, detail="Cannot reach Ollama. Is the Ollama app running?")
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail=f"Ollama error {response.status_code}: {response.text}")
    return response.json()["message"]["content"]


@app.post("/ask")
def ask_question(q: Question):
    """Ask MarketLens a question. Example: {"question": "Why did Apple's revenue change in 2023?"}"""
    if not q.question.strip():
        raise HTTPException(status_code=422, detail="The question is empty")

    with psycopg.connect(DATABASE_URL) as conn:
        context, tickers, years, sources = build_context(conn, q.question)

    answer = ask_llm_text(q.question, context)
    return {
        "answer": answer,
        "companies": tickers,
        "years": years,
        "sources": [
            {"ticker": s["ticker"], "fiscal_year": s["fiscal_year"], "section": s["section"]}
            for s in sources
        ],
    }


# ---------- The dashboard door ----------

@app.get("/financials/{ticker}")
def get_financials(ticker: str):
    """Key numbers for one company, one row per year. Example: /financials/NVDA"""
    ticker = ticker.upper()
    if ticker not in COMPANIES:
        raise HTTPException(status_code=404, detail=f"No company with ticker {ticker}")

    # get_numbers() is the same function the chatbot uses. [] = all years
    with psycopg.connect(DATABASE_URL) as conn:
        table = get_numbers(conn, ticker, [])

    # Turn {(2024, "Revenue"): ("USD", 60.9e9), ...} into one dictionary per year:
    # {"year": 2024, "Revenue": 60900000000.0, "Net income": ...}
    years = {}
    for (fiscal_year, name), (unit, value) in table.items():
        if START_YEAR <= fiscal_year <= END_YEAR:
            years.setdefault(fiscal_year, {"year": fiscal_year})[name] = float(value)

    return {
        "ticker": ticker,
        "name": COMPANIES[ticker]["name"],
        "years": [years[y] for y in sorted(years)],
    }


# ---------- The web pages (frontend) ----------
# Serve the files in frontend/ at http://127.0.0.1:8000/app/
# Keep this at the very end, after all the doors above.
app.mount("/app", StaticFiles(directory=PROJECT_ROOT / "frontend", html=True), name="frontend")
