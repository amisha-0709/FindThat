# FindThat.

**Your personal search engine for digital memory.**
Find what you remember, even when you don't remember where you saw it.

FindThat is one natural-language search across your screenshots, documents,
browser history and bookmarks. You search by what you remember ("that purple
project management website I saw last week"), not by file name or exact keywords.

## Status

Hackathon MVP, built feature by feature, one pull request per feature.

### Who builds what

| Data source | How | Owner | Folder | Status |
|---|---|---|---|---|
| Bookmarks and history | Chrome API | Amisha | `extension/`, `ingestion/history.py`, `ingestion/bookmarks.py`, `ingestion/chrome_import.py` | ✅ done |
| Screenshots | OCR + vision | Manish | `ingestion/screenshots.py` | ✅ in `main` |
| Files (PDF, DOCX, TXT) | Text extraction | Justin | `ingestion/documents.py` | to do |

Shared parts:

| Part | Folder | Status |
|---|---|---|
| Common item schema | `storage/models.py` | ✅ in `main` |
| Storage (SQLite + ChromaDB) | `storage/database.py`, `storage/vector_store.py` | ✅ in review |
| Embeddings, hybrid search and ranking | `search/` | ✅ in review |
| Streamlit interface | `app.py` | to do |

Every source returns a list of `Item`s (see below), so each feature can be
built and tested on its own before search and the interface are ready.

## Setup

Requires Python 3.10 or newer.

```bash
git clone https://github.com/amisha-0709/FindThat.git
cd FindThat
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env           # then add your GEMINI_API_KEY (optional)
```

The virtual environment (`.venv/`) is not committed: every teammate creates
their own from `requirements.txt`. If you add a package, add it to
`requirements.txt` in the same pull request.

Run the tests with `pytest`.

## Importing Chrome history and bookmarks

1. Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**
   and choose the `extension/` folder.
2. Click the FindThat icon and choose **Import browsing history** (pick 7, 30
   or 90 days) or **Import bookmarks**. Chrome asks for permission the first
   time; the extension can't read either before you allow it.
3. The extension saves `findthat-export-history-<date>.json` or
   `findthat-export-bookmarks-<date>.json` to your Downloads folder.

Preview what FindThat will index from a file:

```bash
python -m ingestion.chrome_import demo_data/sample_history_export.json
```

For the app and search code, `parse_chrome_file(file_bytes)` in
`ingestion/chrome_import.py` turns any of these files into a list of `Item`s.
It also accepts Chrome's own `Bookmarks` file from the profile folder, for
people who would rather not install the extension. Re-importing a URL updates
its item instead of duplicating it.

Chrome's history API gives titles, addresses, visit counts and visit times,
not page contents or screenshots, so history is searchable by those.
`demo_data/` holds small sample exports for demos and tests.

## Search

Every source goes through one pipeline, `SearchEngine.index(items)`: it drops
items that match your privacy exclusions or have no text, de-duplicates by id
(re-importing updates an item instead of copying it), stores the item in SQLite
and its vector in ChromaDB, all under `data/` on your machine.

```python
from search.retrieval import SearchEngine
from ingestion.chrome_import import parse_chrome_file

engine = SearchEngine("data")
engine.index(parse_chrome_file(open("demo_data/sample_history_export.json", "rb").read()))
response = engine.search("hackathon prize I saw last week")
for hit in response.results:
    print(hit.score, hit.strength, hit.item.title, hit.reasons)
```

Or from the command line, before the app exists:

```bash
python -m search.retrieval --import demo_data/*.json
python -m search.retrieval "that job posting needing LangGraph"
```

How a query is answered:

1. **Understand it** (`search/query_parser.py`, offline rules): dates such as
   "yesterday", "last week" or "3 days ago"; source words ("screenshot", "PDF",
   "bookmarked") become filters, vaguer ones ("website", "visited") only nudge
   the ranking; colours; keywords.
2. **Find candidates**: the 200 nearest items by meaning, plus every item that
   contains a keyword.
3. **Rank** (`search/ranking.py`) with the spec's weights: meaning 55%,
   keywords 25% (rare words count more), time 15%, colours and source hints 5%.
   If nothing falls in the remembered dates, the date filter is relaxed and
   reported instead of returning nothing.
4. **Explain**: each result has reasons ("Mentions hackathon, prize",
   "Seen 2 days ago, matching “last week”") and a strength label. A document
   appears once, with its best-matching section.

Embeddings come from the local `all-MiniLM-L6-v2` model (about 90 MB,
downloaded on first use, then offline). If it can't be loaded, a weaker
built-in hashing embedder keeps search working; tests use it on purpose
(`FINDTHAT_EMBEDDER=hash`).

`engine.index` and `engine.remove` fit the background watcher's
`on_index`/`on_remove` callbacks, and are safe to call from its thread while
the app searches. `engine.set_exclusions(["*bank*", "medical"])` removes
matching items and keeps them out from then on.

## The common item format

Every source is converted to the same `Item` (see `storage/models.py`), so one
search engine works across all of them:

```json
{
  "id": "item_001",
  "source_type": "screenshot",
  "title": "AI Internship Opportunity",
  "content": "Looking for Python, n8n and LangGraph skills",
  "description": "Job listing with a blue background",
  "tags": ["AI", "internship", "Python"],
  "visual_attributes": ["blue", "job listing"],
  "timestamp": "2026-12-18T10:30:00",
  "original_reference": "screenshots/job.png",
  "location": "",
  "parent_id": ""
}
```

`source_type` is one of `screenshot`, `file`, `history`, `bookmark`.
`location` says where inside the original the content is (e.g. `page 3`), and
`parent_id` groups the chunks of one document.

## Privacy

FindThat keeps its index on your machine. `data/`, `.env` and extension exports
are git-ignored, so personal data never ends up in the repository.
