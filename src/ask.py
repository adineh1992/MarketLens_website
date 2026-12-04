"""
MarketLens chatbot: ask a question in English, get an answer built from YOUR data.

How it works (RAG = Retrieval-Augmented Generation):
  1) Retrieval   - find which company and years the question is about, then
                   fetch the numbers from PostgreSQL and the closest paragraphs from Chroma
  2) Augmented   - put those numbers and paragraphs into one prompt, together with the question
  3) Generation  - send the prompt to a local LLM (llama3.2) that Ollama runs on your laptop,
                   and print the answer

The model never touches a database. This program is the only thing that talks to both.

Run it from the project folder (Ollama must be running, and llama3.2 pulled):
    python src/ask.py "Why did Nvidia's revenue jump in 2024, and what could stop it?"
    python src/ask.py            (no question = chat mode, type "exit" to stop)
"""

import json
import os
import re
import sys
from pathlib import Path

import psycopg
import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from config.companies import COMPANIES  # noqa: E402
from search import search  # noqa: E402

OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_MODEL = "llama3.2"

# How many paragraphs (chunks) to take from Chroma for each company
CHUNKS_PER_COMPANY = 3
# ...plus this many from Item 1A (Risk Factors), so we always have the risks too
RISK_CHUNKS_PER_COMPANY = 2

# Other words people use for our companies (lower case)
NICKNAMES = {
    "apple": "AAPL",
    "microsoft": "MSFT",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "amazon": "AMZN",
    "meta": "META",
    "facebook": "META",
    "nvidia": "NVDA",
    "tesla": "TSLA",
}

# The financial numbers we show the model (concept name in the database -> easy name)
KEY_CONCEPTS = {
    "Revenues": "Revenue",
    "RevenueFromContractWithCustomerExcludingAssessedTax": "Revenue",
    "GrossProfit": "Gross profit",
    "OperatingIncomeLoss": "Operating income",
    "NetIncomeLoss": "Net income",
    "ResearchAndDevelopmentExpense": "R&D expense",
    "EarningsPerShareDiluted": "EPS (diluted)",
    "Assets": "Total assets",
    "Liabilities": "Total liabilities",
    "StockholdersEquity": "Shareholders' equity",
    "CashAndCashEquivalentsAtCarryingValue": "Cash",
}

SYSTEM_PROMPT = """You are MarketLens, a financial analyst assistant.
Answer ONLY from the CONTEXT below (numbers from 10-K financial data and passages from 10-K reports).
Rules:
- If the question is about money (revenue, income, growth...), you MUST quote the exact numbers
  from FINANCIAL NUMBERS, for example "Revenue grew from $27.0B (FY2023) to $60.9B (FY2024)".
- For a change between years, copy the sentence from the CHANGES lines (already calculated).
  Never do math yourself, and never change "went up" / "went down".
- Do not mention the words CONTEXT, CHANGES or FINANCIAL NUMBERS in your answer; just give the facts.
- For risks ("what could stop it", "what could go wrong"), use the Item 1A (Risk Factors) passages.
- If the context does not contain the answer, say "I don't have that in my data." Do not guess.
- After each fact, name its source in brackets, like [NVDA FY2024 Item 1A] or [NVDA FY2024 financials].
- Keep the answer short and clear: a few sentences."""


# ---------- 1) Retrieval: understand the question ----------

def find_tickers(question):
    """Which of our companies does the question talk about?"""
    found = []
    words = re.findall(r"[A-Za-z]+", question)
    for word in words:
        ticker = None
        if word.upper() in COMPANIES and (word.isupper() or len(word) > 4):
            ticker = word.upper()
        elif word.lower() in NICKNAMES:
            ticker = NICKNAMES[word.lower()]
        if ticker and ticker not in found:
            found.append(ticker)
    return found


def find_years(question):
    """Which years does the question mention? (for example 2023, 2024)"""
    return sorted({int(y) for y in re.findall(r"\b(20[1-3]\d)\b", question)})


# ---------- 1a) Retrieval from PostgreSQL: the numbers ----------

def get_numbers(conn, ticker, years):
    """Key financial numbers for one company. If years are given, also take the year before (to compare)."""
    sql = """
        SELECT f.fiscal_year, f.concept, f.unit, f.value
        FROM financial_facts f
        JOIN companies c ON c.cik = f.cik
        WHERE c.ticker = %s
          AND f.concept = ANY(%s)
          AND f.unit IN ('USD', 'USD/shares')
    """
    params = [ticker, list(KEY_CONCEPTS)]
    if years:
        wanted = sorted(set(years) | {y - 1 for y in years})
        sql += " AND f.fiscal_year = ANY(%s)"
        params.append(wanted)
    sql += " ORDER BY f.fiscal_year, f.concept"

    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    # One value per (year, easy name). If a company has both revenue concepts, keep the first one found.
    table = {}
    for fiscal_year, concept, unit, value in rows:
        name = KEY_CONCEPTS[concept]
        table.setdefault((fiscal_year, name), (unit, value))
    return table


def format_value(unit, value):
    value = float(value)
    if unit == "USD/shares":
        return f"${value:.2f} per share"
    if abs(value) >= 1e9:
        return f"${value / 1e9:,.1f}B"
    return f"${value / 1e6:,.1f}M"


def numbers_to_text(ticker, table):
    if not table:
        return f"(no financial numbers found for {ticker})"
    lines = []
    for (fiscal_year, name), (unit, value) in sorted(table.items()):
        lines.append(f"[{ticker} FY{fiscal_year} financials] {name}: {format_value(unit, value)}")

    # LLMs are bad at math, so Python calculates the changes and the model only reads them
    changes = []
    for (fiscal_year, name), (unit, value) in sorted(table.items()):
        previous = table.get((fiscal_year - 1, name))
        if previous is None or float(previous[1]) == 0:
            continue
        old_value, new_value = float(previous[1]), float(value)
        diff = new_value - old_value
        percent = diff / abs(old_value) * 100
        direction = "up" if diff >= 0 else "down"
        if unit == "USD/shares":
            amount = f"${abs(diff):.2f} per share"
        else:
            amount = format_value(unit, abs(diff))
        # A full ready-made sentence, so the small model can copy it and not mix up "up" and "down"
        went = "went up" if diff >= 0 else "went down"
        changes.append(
            f"[{ticker} FY{fiscal_year - 1}-FY{fiscal_year} financials] {name} {went} from "
            f"{format_value(unit, old_value)} in FY{fiscal_year - 1} to {format_value(unit, new_value)} "
            f"in FY{fiscal_year}, {direction} {amount} ({percent:+.1f}%)."
        )
    if changes:
        lines.append("CHANGES (calculated):")
        lines += changes
    return "\n".join(lines)


# ---------- 1b) Retrieval from Chroma: the paragraphs ----------

def get_passages(question, ticker, years):
    """
    The paragraphs closest in meaning to the question (uses search() from search.py).
    We take some from any section, plus some from Item 1A (Risk Factors),
    so the model always sees what could go wrong, not only the good news.
    """
    year = years[-1] if len(years) == 1 else None
    hits = search(question, ticker=ticker, year=year, k=CHUNKS_PER_COMPANY)
    risk_hits = search(question, ticker=ticker, year=year, section="Item 1A", k=RISK_CHUNKS_PER_COMPANY)
    if not hits and year:
        # Maybe there is no 10-K text for that year; try all years
        hits = search(question, ticker=ticker, k=CHUNKS_PER_COMPANY)
        risk_hits = search(question, ticker=ticker, section="Item 1A", k=RISK_CHUNKS_PER_COMPANY)

    # Put them together without duplicates (the same chunk can come back twice)
    seen = set()
    result = []
    for hit in hits + risk_hits:
        if hit["id"] not in seen:
            seen.add(hit["id"])
            result.append(hit)
    return result


def passages_to_text(hits):
    blocks = []
    for hit in hits:
        source = f"[{hit['ticker']} FY{hit['fiscal_year']} {hit['section']}]"
        blocks.append(f"{source}\n{hit['text']}")
    return "\n\n".join(blocks)


# ---------- 2) Augmented: build the prompt ----------

def build_context(conn, question):
    tickers = find_tickers(question)
    years = find_years(question)

    parts = []
    sources = []
    if tickers:
        for ticker in tickers:
            parts.append("FINANCIAL NUMBERS:\n" + numbers_to_text(ticker, get_numbers(conn, ticker, years)))
            hits = get_passages(question, ticker, years)
            parts.append("PASSAGES FROM 10-K REPORTS:\n" + passages_to_text(hits))
            sources += hits
    else:
        # No company named: only search the text, across all companies
        hits = search(question, k=CHUNKS_PER_COMPANY + 2)
        parts.append("PASSAGES FROM 10-K REPORTS:\n" + passages_to_text(hits))
        sources += hits

    return "\n\n".join(parts), tickers, years, sources


# ---------- 3) Generation: ask the LLM through Ollama ----------

def ask_llm(question, context):
    """Send the prompt to Ollama and print the answer word by word (streaming)."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"CONTEXT:\n{context}\n\nQUESTION: {question}\n\n"
            # Small models forget rules after a long context, so we repeat the key rule at the end
            "Remember: quote the exact numbers from FINANCIAL NUMBERS, use Item 1A for risks, "
            "and cite a source in brackets after each fact."
        )},
    ]
    body = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": True,
        "options": {"temperature": 0.1},  # low = stick to the facts, less "creative"
    }
    try:
        response = requests.post(OLLAMA_URL, json=body, stream=True, timeout=300)
    except requests.exceptions.ConnectionError:
        print("Cannot reach Ollama at localhost:11434. Is the Ollama app running?")
        return
    if response.status_code != 200:
        print(f"Ollama error {response.status_code}: {response.text}")
        return

    for line in response.iter_lines():
        if not line:
            continue
        piece = json.loads(line)
        print(piece.get("message", {}).get("content", ""), end="", flush=True)
        if piece.get("done"):
            break
    print()


def answer(conn, question, show_context=False):
    context, tickers, years, sources = build_context(conn, question)
    print(f"\n(companies: {', '.join(tickers) or 'any'} | years: {', '.join(map(str, years)) or 'any'} "
          f"| {len(sources)} passages)")
    if show_context:
        print("\n----- CONTEXT SENT TO THE MODEL -----\n" + context + "\n-------------------------------------")
    print("\nAnswer:")
    ask_llm(question, context)


def main():
    load_dotenv(PROJECT_ROOT / ".env")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL is missing. Check your .env file.")
        return

    args = sys.argv[1:]
    show_context = "--show-context" in args
    args = [a for a in args if a != "--show-context"]

    with psycopg.connect(database_url) as conn:
        if args:
            answer(conn, " ".join(args), show_context)
            return

        print("MarketLens chatbot. Ask in English. Type exit to stop.")
        while True:
            question = input("\nYou: ").strip()
            if question.lower() in ("exit", "quit", ""):
                break
            answer(conn, question, show_context)


if __name__ == "__main__":
    main()
