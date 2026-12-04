"""
Step 2 of MarketLens: download the 10-K reports (.htm files).

It reads data/raw/<TICKER>/10k_filings_index.json (made by ingest_edgar.py)
and saves each report in data/raw/<TICKER>/10k/.
Files that are already downloaded are skipped, so you can run it again safely.

Run it from the project folder (after ingest_edgar.py):
    python src/download_10k_html.py
"""

import json
import sys
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config.companies import COMPANIES, USER_AGENT, USER_EMAIL  # noqa: E402

RAW_DIR = PROJECT_ROOT / "data" / "raw"

# SEC rule: at most 10 requests per second. We wait 0.2 s after each request.
WAIT_SECONDS = 0.2

session = requests.Session()
session.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"})


def main():
    if "example.com" in USER_EMAIL:
        print("Please put your real name and email in config/companies.py first.")
        sys.exit(1)

    for ticker in COMPANIES:
        index_path = RAW_DIR / ticker / "10k_filings_index.json"
        if not index_path.exists():
            print(f"{ticker}: {index_path} not found. Run src/ingest_edgar.py first.")
            continue

        with open(index_path, encoding="utf-8") as f:
            index = json.load(f)

        out_dir = RAW_DIR / ticker / "10k"
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"\n=== {ticker}: {len(index)} reports ===")

        for item in index:
            # Example name: 2024_0000320193-24-000123.htm
            file_path = out_dir / f"{item['fiscal_year']}_{item['accession_number']}.htm"
            if file_path.exists():
                print(f"  skip (already have) {file_path.name}")
                continue

            print(f"  GET {item['url']}")
            response = session.get(item["url"], timeout=60)
            time.sleep(WAIT_SECONDS)
            response.raise_for_status()

            file_path.write_bytes(response.content)
            size_mb = len(response.content) / 1_000_000
            print(f"  saved {file_path.relative_to(PROJECT_ROOT)} ({size_mb:.1f} MB)")

    print("\nDone! Look in data/raw/<TICKER>/10k/")


if __name__ == "__main__":
    main()
