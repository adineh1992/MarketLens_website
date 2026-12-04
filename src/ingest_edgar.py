"""
Step 1 of MarketLens: get data from SEC EDGAR.

For each company it saves, in data/raw/<TICKER>/:
  - submissions.json        the company's full filing list
  - 10k_filings_index.json  only the 10-K reports from START_YEAR to END_YEAR
  - companyfacts.json       the financial numbers (XBRL facts)

Run it from the project folder:
    python src/ingest_edgar.py
"""

import json
import sys
import time
from pathlib import Path

import requests

# Let Python find the "config" folder (it is one level above "src")
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config.companies import COMPANIES, END_YEAR, START_YEAR, USER_AGENT, USER_EMAIL  # noqa: E402

RAW_DIR = PROJECT_ROOT / "data" / "raw"

# SEC rule: at most 10 requests per second. We wait 0.2 s after each request (= 5 per second).
WAIT_SECONDS = 0.2

session = requests.Session()
session.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"})


def get_json(url):
    """Download a URL and return the JSON data. Waits a little to respect the SEC limit."""
    print(f"  GET {url}")
    response = session.get(url, timeout=30)
    time.sleep(WAIT_SECONDS)
    response.raise_for_status()  # stop with an error if the SEC says no (403, 404, ...)
    return response.json()


def save_json(data, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"  saved {path.relative_to(PROJECT_ROOT)}")


def get_all_filings(cik, submissions):
    """
    The SEC puts the newest ~1000 filings in "recent".
    Older filings are in extra files. We download the extra files we need
    and return one combined list of filings.
    """
    recent = submissions["filings"]["recent"]
    columns = list(recent.keys())
    filings = [dict(zip(columns, values)) for values in zip(*recent.values())]

    for extra in submissions["filings"].get("files", []):
        # Skip extra files that end before the years we want
        if int(extra["filingTo"][:4]) < START_YEAR:
            continue
        older = get_json(f"https://data.sec.gov/submissions/{extra['name']}")
        columns = list(older.keys())
        filings += [dict(zip(columns, values)) for values in zip(*older.values())]

    return filings


def build_10k_index(ticker, cik, filings):
    """Keep only 10-K reports whose fiscal year (report date) is between START_YEAR and END_YEAR."""
    cik_number = int(cik)  # "0000320193" -> 320193 (the archive URL has no leading zeros)
    index = []
    for filing in filings:
        if filing.get("form") != "10-K":
            continue
        report_date = filing.get("reportDate") or filing["filingDate"]
        fiscal_year = int(report_date[:4])
        if not (START_YEAR <= fiscal_year <= END_YEAR):
            continue
        accession = filing["accessionNumber"]
        index.append({
            "ticker": ticker,
            "cik": cik,
            "form": filing["form"],
            "fiscal_year": fiscal_year,
            "report_date": filing.get("reportDate"),
            "filing_date": filing["filingDate"],
            "accession_number": accession,
            "primary_document": filing["primaryDocument"],
            "url": (
                f"https://www.sec.gov/Archives/edgar/data/{cik_number}/"
                f"{accession.replace('-', '')}/{filing['primaryDocument']}"
            ),
        })
    index.sort(key=lambda item: item["fiscal_year"])
    return index


def main():
    if "example.com" in USER_EMAIL:
        print("Please put your real name and email in config/companies.py first.")
        sys.exit(1)

    for ticker, company in COMPANIES.items():
        cik = company["cik"]
        print(f"\n=== {ticker} ({company['name']}), CIK {cik} ===")
        company_dir = RAW_DIR / ticker

        # 1) Filing list
        submissions = get_json(f"https://data.sec.gov/submissions/CIK{cik}.json")
        save_json(submissions, company_dir / "submissions.json")

        # 2) 10-K list for our years
        filings = get_all_filings(cik, submissions)
        index = build_10k_index(ticker, cik, filings)
        save_json(index, company_dir / "10k_filings_index.json")
        print(f"  found {len(index)} 10-K reports: {[item['fiscal_year'] for item in index]}")

        # 3) Financial numbers (XBRL company facts)
        facts = get_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json")
        save_json(facts, company_dir / "companyfacts.json")

    print("\nDone! Look in the data/raw folder.")


if __name__ == "__main__":
    main()
