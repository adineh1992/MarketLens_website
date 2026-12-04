"""
MarketLens settings: the companies, their SEC CIK numbers, the years,
and your name and email for the SEC User-Agent header.
"""

# The SEC asks every program to say who it is (name + email).
# Change these two lines to your real name and email before you run the code.
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=True)

USER_NAME = os.getenv("USER_NAME", "Your Name")
USER_EMAIL = os.getenv("USER_EMAIL", "your.email@example.com")

USER_AGENT = f"{USER_NAME} {USER_EMAIL}"

# Years we want (10-K reports whose fiscal year ends in these years)
START_YEAR = 2018
END_YEAR = 2025

# Ticker -> company name and CIK (Central Index Key, the SEC company ID).
# CIK numbers checked against https://www.sec.gov/files/company_tickers.json
COMPANIES = {
    "AAPL": {"name": "Apple Inc.", "cik": "0000320193"},
    "MSFT": {"name": "Microsoft Corp", "cik": "0000789019"},
    "GOOGL": {"name": "Alphabet Inc.", "cik": "0001652044"},
    "AMZN": {"name": "Amazon.com Inc.", "cik": "0001018724"},
    "META": {"name": "Meta Platforms Inc.", "cik": "0001326801"},
    "NVDA": {"name": "NVIDIA Corp", "cik": "0001045810"},
    "TSLA": {"name": "Tesla Inc.", "cik": "0001318605"},
}
