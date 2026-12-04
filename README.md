# MarketLens

MarketLens is a learning project that turns company financial data from SEC EDGAR into a simple web app with two tabs:

- **Dashboard**: browse companies and see their key financial numbers in charts.
- **Chatbot**: ask questions about the companies in plain English. Answers come from their 10-K reports.

## How it works
- **Data:** Python scripts download financial data and 10-K reports from SEC EDGAR.
- **Database:** the data is stored in PostgreSQL, and the 10-K text is turned into vectors for search.
- **Backend:** a FastAPI server that serves the data and the chatbot.
- **Chatbot:** a local LLM (run with Ollama) that answers using the most relevant parts of the 10-K text.
- **Frontend:** plain HTML and JavaScript, with Chart.js for the charts.
- **Sharing:** a Cloudflare Quick Tunnel creates a public link from my own computer.

## Tech stack
Python, PostgreSQL, FastAPI, Ollama, HTML/JavaScript, Chart.js, Cloudflare Tunnel

## Status
This is an experimental project that I built while learning data science.