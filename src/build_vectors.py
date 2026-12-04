"""
Step 4 of MarketLens: turn the 10-K text into vectors and store them in Chroma.

For every report in data/raw/<TICKER>/10k/*.htm it:
  1) reads the HTML with BeautifulSoup and keeps only the text
  2) cuts out three sections: Item 1 (Business), Item 1A (Risk Factors), Item 7 (MD&A)
  3) cuts each section into chunks of about 1000 characters (200 characters overlap)
  4) turns each chunk into a vector with sentence-transformers (all-MiniLM-L6-v2)
  5) saves the chunks, vectors and metadata in Chroma (./chroma_db, collection "filings")

Every chunk id is built from ticker + fiscal year + section + index,
so you can run it again safely: nothing is duplicated.
No API keys are needed. The first run downloads the model (about 90 MB).

Run it from the project folder (after download_10k_html.py):
    python src/build_vectors.py
"""

import re
import sys
import warnings
from pathlib import Path

import chromadb
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from sentence_transformers import SentenceTransformer

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config.companies import COMPANIES  # noqa: E402

# Some 10-K files start like XML. Reading them as HTML works fine, so we hide that warning.
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

RAW_DIR = PROJECT_ROOT / "data" / "raw"
CHROMA_DIR = PROJECT_ROOT / "chroma_db"
COLLECTION_NAME = "filings"
MODEL_NAME = "all-MiniLM-L6-v2"

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200

# A section shorter than this is probably a table of contents line, not the real section
MIN_SECTION_CHARS = 2000

# Each section: where it starts, and where it ends (the start of the next item).
# "^" means the match must be at the start of a line, so "see Item 1A" inside a sentence does not count.
SECTIONS = {
    "Item 1": {
        "start": r"^\s*item\s*1\s*[.:\-–—]?\s*business\b",
        "end": r"^\s*item\s*1a\b",
    },
    "Item 1A": {
        "start": r"^\s*item\s*1a\s*[.:\-–—]?\s*risk\s+factors\b",
        "end": r"^\s*item\s*(1b|1c|2)\b",
    },
    "Item 7": {
        "start": r"^\s*item\s*7\s*[.:\-–—]?\s*management",
        "end": r"^\s*item\s*(7a|8)\b",
    },
}


# HTML tags that start a new line (paragraphs, rows, ...). Other tags, like <span>,
# stay inside the line, so "B<span>USINESS</span>" becomes "BUSINESS", not "B" + new line + "USINESS".
BLOCK_TAGS = ["p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"]
NEW_LINE = "\ue000"  # a temporary marker, replaced by a real new line at the end


def html_to_text(html):
    """Keep only the visible text, one paragraph per line."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    # Inline XBRL filings hide extra data in <ix:header>; it is not part of the text
    for tag in soup.find_all(re.compile(r"^ix:header$")):
        tag.decompose()

    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before(NEW_LINE)
        tag.insert_after(NEW_LINE)
    for cell in soup.find_all(["td", "th"]):
        cell.insert_after(" ")

    text = soup.get_text()
    # New lines inside the HTML source are just spaces; only our markers are real new lines
    text = re.sub(r"\s+", " ", text.replace("\u200b", ""))
    lines = [line.strip() for line in text.split(NEW_LINE)]
    return "\n".join(line for line in lines if line)


def extract_section(text, start_pattern, end_pattern):
    """
    Find the section between start_pattern and end_pattern.
    The table of contents also matches, so we try the LAST match first.
    If that one is too short (for example a page header), we try the match before it.
    """
    flags = re.IGNORECASE | re.MULTILINE
    starts = list(re.finditer(start_pattern, text, flags))

    for match in reversed(starts):
        end = re.compile(end_pattern, flags).search(text, match.end())
        section = text[match.start(): end.start() if end else len(text)].strip()
        if len(section) >= MIN_SECTION_CHARS:
            return section
    return ""


def split_long_paragraph(paragraph):
    """A paragraph longer than CHUNK_SIZE is cut into sentences, never in the middle of a word."""
    pieces = []
    for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
        # A very long sentence is cut at the last space before CHUNK_SIZE
        while len(sentence) > CHUNK_SIZE:
            cut = sentence.rfind(" ", 0, CHUNK_SIZE)
            if cut <= 0:
                cut = CHUNK_SIZE
            pieces.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        if sentence:
            pieces.append(sentence)
    return pieces


def overlap_tail(chunk, size):
    """The last `size` characters of a chunk, starting at a whole word."""
    if size <= 0:
        return ""
    tail = chunk[-size:]
    space = tail.find(" ")
    return tail[space + 1:] if 0 <= space < len(tail) - 1 else tail


def chunk_text(text):
    """Join paragraphs until a chunk is about CHUNK_SIZE characters, then start a new one."""
    # Each piece remembers how it joins the text before it:
    # "\n" for a new paragraph, " " for the next sentence of the same long paragraph
    pieces = []
    for paragraph in text.split("\n"):
        if len(paragraph) > CHUNK_SIZE:
            sentences = split_long_paragraph(paragraph)
            pieces.append((sentences[0], "\n"))
            pieces.extend((sentence, " ") for sentence in sentences[1:])
        else:
            pieces.append((paragraph, "\n"))

    chunks = []
    current = ""
    for piece, joiner in pieces:
        if current and len(current) + 1 + len(piece) > CHUNK_SIZE:
            chunks.append(current)
            # Repeat the end of the last chunk (up to CHUNK_OVERLAP chars), but stay under CHUNK_SIZE
            current = overlap_tail(current, min(CHUNK_OVERLAP, CHUNK_SIZE - 1 - len(piece)))
        current = f"{current}{joiner}{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks


def process_file(file_path, ticker, model, collection, not_found):
    # File names look like 2024_0000320193-24-000123.htm
    fiscal_year = int(file_path.name.split("_")[0])
    html = file_path.read_text(encoding="utf-8", errors="ignore")
    text = html_to_text(html)

    total = 0
    for section_name, patterns in SECTIONS.items():
        section_text = extract_section(text, patterns["start"], patterns["end"])
        if not section_text:
            print(f"    {section_name}: NOT FOUND (skipped)")
            not_found.append(f"{file_path.parent.parent.name}/{file_path.name}: {section_name}")
            continue

        chunks = chunk_text(section_text)
        section_key = section_name.lower().replace(" ", "")  # "Item 1A" -> "item1a"
        ids = [f"{ticker}_{fiscal_year}_{section_key}_{i:04d}" for i in range(len(chunks))]
        metadatas = [
            {
                "ticker": ticker,
                "company": COMPANIES[ticker]["name"],
                "fiscal_year": fiscal_year,
                "section": section_name,
                "chunk_index": i,
                "source_file": file_path.name,
            }
            for i in range(len(chunks))
        ]

        # Remove old chunks of this section first, in case the new run makes fewer chunks
        collection.delete(
            where={"$and": [
                {"ticker": ticker},
                {"fiscal_year": fiscal_year},
                {"section": section_name},
            ]}
        )

        embeddings = model.encode(chunks, batch_size=32, normalize_embeddings=True)
        # upsert = insert new ids, replace existing ids (so no duplicates)
        collection.upsert(
            ids=ids,
            documents=chunks,
            embeddings=embeddings.tolist(),
            metadatas=metadatas,
        )
        print(f"    {section_name}: {len(section_text):,} chars -> {len(chunks)} chunks")
        total += len(chunks)
    return total


def main():
    print(f"Loading model {MODEL_NAME} (the first time it is downloaded, please wait)...")
    model = SentenceTransformer(MODEL_NAME)

    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    grand_total = 0
    not_found = []
    for ticker in COMPANIES:
        files = sorted((RAW_DIR / ticker / "10k").glob("*.htm"))
        if not files:
            print(f"\n{ticker}: no .htm files found. Run src/download_10k_html.py first.")
            continue

        print(f"\n=== {ticker}: {len(files)} reports ===")
        for n, file_path in enumerate(files, start=1):
            print(f"  [{n}/{len(files)}] {file_path.name}")
            grand_total += process_file(file_path, ticker, model, collection, not_found)

    print(f"\nDone! {grand_total} chunks saved in this run.")
    if not_found:
        print(f"\n{len(not_found)} sections were NOT FOUND:")
        for item in not_found:
            print(f"  {item}")
    print(f"The collection '{COLLECTION_NAME}' now has {collection.count()} chunks in {CHROMA_DIR}")


if __name__ == "__main__":
    main()
