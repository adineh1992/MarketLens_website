"""
Step 3 of MarketLens: put the SEC data into the PostgreSQL database.

It does two things:
  1) runs db/schema.sql (creates the 3 tables if they are not there yet)
  2) reads data/raw/<TICKER>/*.json and loads companies, filings and financial_facts

financial_facts keeps only annual values from 10-K reports, fiscal years START_YEAR to END_YEAR.
You can run it again safely: rows that already exist are updated, never duplicated.

The database address comes from DATABASE_URL in the .env file (never from the code).

Run it from the project folder (after ingest_edgar.py):
    python src/load_to_postgres.py
"""

import json
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config.companies import COMPANIES, END_YEAR, START_YEAR  # noqa: E402

RAW_DIR = PROJECT_ROOT / "data" / "raw"
SCHEMA_FILE = PROJECT_ROOT / "db" / "schema.sql"

# An annual period is about one year long (52 or 53 weeks = 364 or 371 days)
MIN_YEAR_DAYS = 350
MAX_YEAR_DAYS = 380


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_company(cur, ticker, cik, submissions):
    cur.execute(
        """
        INSERT INTO companies (cik, ticker, name, sic, sic_description, fiscal_year_end,
                               state_of_incorporation, exchanges, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (cik) DO UPDATE SET
            ticker = EXCLUDED.ticker,
            name = EXCLUDED.name,
            sic = EXCLUDED.sic,
            sic_description = EXCLUDED.sic_description,
            fiscal_year_end = EXCLUDED.fiscal_year_end,
            state_of_incorporation = EXCLUDED.state_of_incorporation,
            exchanges = EXCLUDED.exchanges,
            updated_at = now()
        """,
        (
            cik,
            ticker,
            submissions.get("name") or COMPANIES[ticker]["name"],
            submissions.get("sic"),
            submissions.get("sicDescription"),
            submissions.get("fiscalYearEnd"),
            submissions.get("stateOfIncorporation"),
            ", ".join(e for e in submissions.get("exchanges", []) if e),
        ),
    )


def load_filings(cur, cik, index):
    rows = [
        (
            item["accession_number"],
            cik,
            item["form"],
            item["fiscal_year"],
            item.get("report_date") or None,
            item["filing_date"],
            item.get("primary_document"),
            item.get("url"),
        )
        for item in index
    ]
    cur.executemany(
        """
        INSERT INTO filings (accession_number, cik, form, fiscal_year, report_date,
                             filing_date, primary_document, url)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (accession_number) DO UPDATE SET
            form = EXCLUDED.form,
            fiscal_year = EXCLUDED.fiscal_year,
            report_date = EXCLUDED.report_date,
            filing_date = EXCLUDED.filing_date,
            primary_document = EXCLUDED.primary_document,
            url = EXCLUDED.url
        """,
        rows,
    )
    return len(rows)


def is_annual(fact):
    """True for balance-sheet values (no start date) or periods that are about one year long."""
    if not fact.get("start"):
        return True
    days = (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days
    return MIN_YEAR_DAYS <= days <= MAX_YEAR_DAYS


def pick_annual_facts(cik, companyfacts):
    """
    Keep only annual values from 10-K reports for our years.
    The same number appears in several 10-Ks (this year and last year),
    so for each period we keep the newest filed value.
    """
    best = {}
    for taxonomy, concepts in companyfacts.get("facts", {}).items():
        for concept, info in concepts.items():
            for unit, facts in info.get("units", {}).items():
                for fact in facts:
                    if fact.get("form") != "10-K" or fact.get("fp") != "FY":
                        continue
                    fiscal_year = int(fact["end"][:4])
                    if not (START_YEAR <= fiscal_year <= END_YEAR):
                        continue
                    if not is_annual(fact):
                        continue
                    key = (taxonomy, concept, unit, fact.get("start"), fact["end"])
                    if key in best and best[key][11] >= fact["filed"]:
                        continue
                    best[key] = (
                        cik,
                        taxonomy,
                        concept,
                        info.get("label"),
                        unit,
                        Decimal(str(fact["val"])),
                        fact.get("start"),
                        fact["end"],
                        fiscal_year,
                        fact["form"],
                        fact.get("frame"),
                        fact["filed"],
                        fact["accn"],
                    )
    return list(best.values())


def load_facts(cur, rows):
    cur.executemany(
        """
        INSERT INTO financial_facts (cik, taxonomy, concept, label, unit, value,
                                     period_start, period_end, fiscal_year, form, frame,
                                     filed, accession_number)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT uq_financial_facts DO UPDATE SET
            label = EXCLUDED.label,
            value = EXCLUDED.value,
            fiscal_year = EXCLUDED.fiscal_year,
            form = EXCLUDED.form,
            frame = EXCLUDED.frame,
            filed = EXCLUDED.filed,
            accession_number = EXCLUDED.accession_number
        """,
        rows,
    )
    return len(rows)


def main():
    load_dotenv(PROJECT_ROOT / ".env")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL not found. Copy .env.example to .env and put your password in it.")
        sys.exit(1)

    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            print(f"Running {SCHEMA_FILE.relative_to(PROJECT_ROOT)} ...")
            cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.commit()

        for ticker, company in COMPANIES.items():
            cik = company["cik"]
            company_dir = RAW_DIR / ticker
            needed = ["submissions.json", "10k_filings_index.json", "companyfacts.json"]
            missing = [name for name in needed if not (company_dir / name).exists()]
            if missing:
                print(f"{ticker}: missing {missing} in {company_dir}. Run src/ingest_edgar.py first.")
                continue

            print(f"\n=== {ticker} ===")
            # One transaction per company: if something fails, nothing half-loaded stays
            with conn.transaction():
                with conn.cursor() as cur:
                    load_company(cur, ticker, cik, read_json(company_dir / "submissions.json"))
                    n_filings = load_filings(cur, cik, read_json(company_dir / "10k_filings_index.json"))
                    facts = pick_annual_facts(cik, read_json(company_dir / "companyfacts.json"))
                    n_facts = load_facts(cur, facts)
            print(f"  filings: {n_filings}, financial_facts: {n_facts}")

        with conn.cursor() as cur:
            for table in ("companies", "filings", "financial_facts"):
                cur.execute(f"SELECT count(*) FROM {table}")
                print(f"{table}: {cur.fetchone()[0]} rows in the database")

    print("\nDone! Open pgAdmin to see the tables.")


if __name__ == "__main__":
    main()
