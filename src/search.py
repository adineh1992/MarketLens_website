"""
Search the 10-K text in Chroma by meaning (semantic search).

Examples (run from the project folder, after build_vectors.py):
    python src/search.py "supply chain risks"
    python src/search.py "competition in cloud" --ticker MSFT
    python src/search.py "AI chips demand" --ticker NVDA --year 2024 --section "Item 7" -k 3

The search() function is also used later by the chatbot.
"""

import argparse
from pathlib import Path

import chromadb
from sentence_transformers import SentenceTransformer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CHROMA_DIR = PROJECT_ROOT / "chroma_db"
COLLECTION_NAME = "filings"
MODEL_NAME = "all-MiniLM-L6-v2"

_model = None
_collection = None


def get_model():
    global _model
    if _model is None:
        _model = SentenceTransformer(MODEL_NAME)
    return _model


def get_collection():
    global _collection
    if _collection is None:
        client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        _collection = client.get_collection(COLLECTION_NAME)
    return _collection


def search(query, ticker=None, year=None, section=None, k=5):
    """Return the k chunks closest in meaning to the query, as a list of dicts."""
    filters = []
    if ticker:
        filters.append({"ticker": ticker.upper()})
    if year:
        filters.append({"fiscal_year": int(year)})
    if section:
        filters.append({"section": section})

    if len(filters) == 0:
        where = None
    elif len(filters) == 1:
        where = filters[0]
    else:
        where = {"$and": filters}

    query_vector = get_model().encode([query], normalize_embeddings=True).tolist()
    result = get_collection().query(query_embeddings=query_vector, n_results=k, where=where)

    hits = []
    for chunk_id, text, meta, distance in zip(
        result["ids"][0], result["documents"][0], result["metadatas"][0], result["distances"][0]
    ):
        hits.append({"id": chunk_id, "text": text, "score": 1 - distance, **meta})
    return hits


def main():
    parser = argparse.ArgumentParser(description="Search 10-K text by meaning")
    parser.add_argument("query", help="what you are looking for, in English")
    parser.add_argument("--ticker", help="for example AAPL")
    parser.add_argument("--year", type=int, help="fiscal year, for example 2024")
    parser.add_argument("--section", choices=["Item 1", "Item 1A", "Item 7"])
    parser.add_argument("-k", type=int, default=5, help="how many results (default 5)")
    args = parser.parse_args()

    hits = search(args.query, args.ticker, args.year, args.section, args.k)
    if not hits:
        print("No results. Did you run src/build_vectors.py?")
        return

    for rank, hit in enumerate(hits, start=1):
        print(f"\n#{rank}  {hit['ticker']} {hit['fiscal_year']} {hit['section']}  "
              f"(chunk {hit['chunk_index']}, score {hit['score']:.3f})")
        print("-" * 70)
        print(hit["text"][:600] + ("..." if len(hit["text"]) > 600 else ""))


if __name__ == "__main__":
    main()
