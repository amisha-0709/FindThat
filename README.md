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
| Files (PDF, DOCX, TXT) | Text extraction | Justin | `ingestion/documents.py` | ✅ in `main` |
| Continuous background indexing | Folder watcher (files, screenshots, Chrome exports) | Justin | `ingestion/watcher.py` | ✅ in `main` |

Shared parts:

| Part | Folder | Status |
|---|---|---|
| Common item schema | `storage/models.py` | ✅ in `main` |
| Storage (SQLite + FTS5 + in-memory vectors), Justin | `storage/` | ✅ in review |
| Hybrid search and ranking, Justin | `search/` | ✅ in review |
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

## Importing files (PDF, DOCX, TXT)

Owner: Justin. Code in `ingestion/documents.py`.

```python
from ingestion.documents import ingest_document, ingest_upload, ingest_folder

items = ingest_document("notes/regression.pdf")             # one file -> list[Item]
items = ingest_upload(uploaded.getvalue(), uploaded.name)   # a Streamlit upload
items, errors = ingest_folder("~/Documents")                # bulk import
```

- Each document is split into chunks of about 1,200 characters. Each chunk is
  one `Item` with `source_type="file"`, and its `location` says where it came
  from (`page 3` for a PDF, `paragraphs 4–6` for DOCX and text), so a result
  can point at the right section and not only the file.
- All chunks of a file share a `parent_id`, so results can be grouped by file.
  Ids come from the file's path, so indexing a file again replaces its chunks
  instead of duplicating them.
- `timestamp` is the file's last-modified time, so "the PDF I saved last week"
  works.
- Uploads are kept in `data/files/` (git-ignored) so "open original" has a
  file to open.
- Scanned PDFs with no text layer, password-protected PDFs and empty files
  are reported with a readable error, not indexed.

Preview what would be indexed:

```bash
python -m ingestion.documents demo_data/documents/
```

`demo_data/documents/` has three small sample files that answer the spec's
example searches (the regression PDF with a housing example, the hackathon with
a ₹50,000 prize, notes on agentic workflows).

## Continuous background indexing

Code in `ingestion/watcher.py`. The watcher checks folders the user chose
every few seconds and indexes what is new, changed or deleted:

| File | Indexed by |
|---|---|
| PDF, DOCX, TXT, Markdown | `ingestion/documents.py` |
| `findthat-export*.json` saved by the Chrome extension | `ingestion/chrome_import.py`, so new browsing activity is picked up from Downloads |
| PNG, JPG, WEBP, BMP, GIF screenshots | `ingestion/screenshots.py` (`process_screenshots`). Local OCR only, unless the user opts in with `Watcher(..., screenshot_consent=True)` |

```python
from ingestion.watcher import Watcher

watcher = Watcher(["~/Documents", "~/Downloads"],
                  on_index=store.upsert,    # receives list[Item]
                  on_remove=store.delete)   # receives list of item ids
thread, stop = watcher.start(interval=10)  # background thread; stop.set() ends it
```

Try it without the app:

```bash
python -m ingestion.watcher ~/Documents ~/Downloads --once
```

- Only the folders you pass are read. Hidden files and folders (`.ssh`,
  `.git`, ...), `.env` files, unfinished downloads and anything you pass with
  `--exclude` (or `exclude=[...]`) are never opened.
- A changed file has its old chunks replaced; a deleted file is removed from
  the index. Deleting a Chrome export does not erase the history it imported.
- Files still being written are picked up on the next pass. A file that can't
  be read is reported once and retried when it changes.
- What has been indexed is remembered in `data/watch_state.json`, so
  restarting FindThat doesn't index everything again, and files added or
  deleted while it was closed are caught up.
- It polls instead of using OS file events: no extra package, the same on
  Windows, macOS and Linux.
- `suggested_folders()` lists the usual places that exist on this machine
  (Desktop, Downloads, Documents, Pictures/Screenshots) for the app to offer.
  Nothing is watched until the user picks folders.
- Each scan returns a `ScanReport`: `indexed`, `updated`, `removed`, `errors`
  (files not indexed, with the reason) and `warnings` (indexed with a fallback,
  e.g. a screenshot read by local OCR because the vision call failed).

## How Files and background indexing fit with the other features

```
 Chrome extension ──► Downloads/findthat-export-*.json ─┐
 Screenshots folder ──► *.png, *.jpg ...                 ├─► Watcher ──► handler ──► list[Item] ──► on_index ─► storage + search
 Documents, Downloads ──► *.pdf, *.docx, *.txt, *.md ────┘      │                                      on_remove ◄─┘
                                                                └─ data/watch_state.json (what's indexed, by file)
 App upload buttons ──► ingest_upload / process_screenshots / parse_chrome_file ──► list[Item] ──► storage + search
```

| Feature (owner) | What it gives the watcher | What the watcher does with it |
|---|---|---|
| Chrome history and bookmarks (Amisha) | `parse_chrome_file(bytes)`; the extension saves exports to Downloads | Indexes each new export automatically. Ids are per URL, so a newer export updates pages instead of duplicating them. Deleting an export from Downloads keeps the history it imported. |
| Screenshots (Manish) | `process_screenshots([path], consent=...)` | Indexes new screenshots as they appear. Cloud vision only with the user's consent, else local OCR. Ids come from the image's bytes, so the same screenshot in two folders is one item, and it stays searchable until the last copy is deleted. |
| Files (Justin) | `ingest_document(path)` | Indexes new and changed documents, replaces the old chunks of a changed file, and removes a deleted file's chunks. |
| Storage and search (Justin) | `Index.upsert(items)` and `Index.delete(ids)` | Connected as `Watcher(folders, on_index=index.upsert, on_remove=index.delete)`. Every source arrives as the same `Item`, so search needs nothing source-specific. With consent, `enrich=enricher.submit` adds cloud descriptions to screenshots in the background. |
| Streamlit app (to do) | asks the user for folders and screenshot consent | Starts `watcher.start()` once (e.g. in `st.cache_resource`), shows `ScanReport` errors and warnings, and calls `watcher.forget(path)` when a user removes a file's result. |

Uploads made in the app go to the same functions, so an uploaded file and a
watched file produce identical items.


## Storage and search

Owner: Justin. Everything runs locally; a search makes no model or cloud call
except turning the query into a vector.

```python
from storage.index import Index
from search.hybrid import search, keyword_only

index = Index("data")                       # data/findthat.db, data/vectors_*.npz, data/.thumbs/
index.upsert(items)                         # list[Item] from any source
response = search(index, "AI internship screenshot I saw last week mentioning Python and LangGraph")
for r in response.results:
    print(r.item.title, r.why)              # ['mentions LangGraph, Python', 'Screenshot · Tue 15 Dec 2026 (last week)']
response.timings                            # ms per stage
keyword_only(index, "langg")                # instant results while typing (prefix match)
```

How a search runs:

1. **Read the query** (`search/query_parser.py`, rules only): dates ("yesterday",
   "last week", "in March", "on Tuesday") and sources ("screenshot", "pdf",
   "bookmark", "website") become filters; the rest is matched.
2. **Three retrievers**, on the filtered items only:
   * meaning: the query vector against every stored vector, exact, in memory (`storage/vector_store.py`)
   * keywords: SQLite FTS5 with BM25, for names, numbers, ids and URLs (`storage/database.py`)
   * entity links: items linked to the technologies, sites, names, tags and colours the
     query names (`storage/entities.py`). This is a light knowledge graph in two SQLite
     tables; it also links the same thing across sources (a screenshot and a web page
     about one job). Entities on more than 2% of all items are too common to help and
     are skipped.
3. **Reciprocal Rank Fusion** merges the three lists; an item found by several rises.
4. Chunks of one document are grouped, and each result says **why** it matched.

### Why it is fast

| What | Choice | Effect |
|---|---|---|
| Query embedding | Model2Vec `potion-base-8M` (static, no torch) by default | ~1 ms per query; loads in under a second |
| Vector search | NumPy matrix in memory, exact | ~1.5 ms over 10,000 items; no misses |
| Keyword search | SQLite FTS5, prefix index | ~0.2 ms; search-as-you-type |
| Repeated queries | LRU cache of query vectors | the model is skipped |
| Result images | 320 px WebP thumbnails made at index time (`data/.thumbs/`) | no full-size screenshots on the results page |
| New screenshots | with consent: local OCR first, cloud description later (`search/enrich.py`) | searchable in about a second; Gemini replies cached by image hash |
| SQLite | WAL, `synchronous=NORMAL`, mmap | fast commits while the watcher writes |

Measured with `python scripts/bench.py` (20 labelled queries, needle items
hidden in generated filler; full table in [docs/benchmark.md](docs/benchmark.md)):

| Embedder | Cold start | Search P50 at 10,000 items | Hit@5 |
|---|---:|---:|---:|
| Model2Vec (default) | 0.7 s | 2.3 ms | 20/20 |
| MiniLM (sentence-transformers) | 4.3 s | 16–124 ms | 20/20 |
| Hashing fallback | 0.1 s | 1.8 ms | 20/20 (16/20 by meaning alone) |

Choose another embedder with `FINDTHAT_EMBEDDER=minilm` (needs
`pip install sentence-transformers`) or `FINDTHAT_EMBEDDER=hash`. Each model
keeps its own vectors, so switching only re-embeds. ChromaDB is still
supported with `Index("data", prefer_chroma=True)` (`pip install chromadb`).
