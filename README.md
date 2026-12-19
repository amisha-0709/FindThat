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
| Storage (SQLite + FTS5 keyword index + entity links + in-memory vectors) | `storage/database.py`, `storage/vector_store.py`, `storage/entities.py` | ✅ in `main`; speed-ups in review |
| Embeddings, hybrid search and ranking | `search/` | ✅ in review |
| Local app (Streamlit) and launchers | `app.py`, `app_support.py`, `run.*` | ✅ in review |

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
cp .env.example .env           # then add your Gemini keys (optional)
```

The virtual environment (`.venv/`) is not committed: every teammate creates
their own from `requirements.txt`. If you add a package, add it to
`requirements.txt` in the same pull request.

Run the tests with `pytest`.

## Running FindThat

FindThat runs on your own computer; there is nothing to deploy. Double-click
the launcher for your system:

| System | Launcher |
|---|---|
| Windows | `run.bat` |
| macOS | `run.command` (the first time: right-click › Open) |
| Linux | `./run.sh` |

The first start creates `.venv` and installs the requirements (a few minutes,
plus about 30 MB for the search model). After that it opens the app in your
browser at `http://localhost:8501`, reachable from this computer only.
Developers can also run `streamlit run app.py` inside their own venv.

In the app:

- **Load sample data** (shown while the index is empty) for a quick demo.
- **Sidebar › Add to your memory**: upload Chrome exports, PDFs, DOCX, TXT or
  screenshots. Screenshots are read with local OCR unless you tick the Gemini box.
- **Sidebar › Watch folders**: index new files in the folders you choose,
  every 10 seconds, while the app runs.
- **Sidebar › Privacy**: patterns that are never indexed, and a button that
  deletes the whole index.
- Each result shows a preview, source and date, why it matched, **Open** (the
  web page or the file in its default app) and **Remove** (from the index only).

Streamlit's usage statistics are turned off in `.streamlit/config.toml`.

## Desktop app

The same index, in a search bar you can call up from anywhere. Double-click
`desktop.bat` (Windows) or `desktop.command` (macOS), or run `./desktop.sh`
(Linux). It waits in the system tray.

| Do this | With |
|---|---|
| Show or hide the search bar | `Ctrl+Shift+Space` |
| Open it and start listening | `Ctrl+Alt+F` |
| Speak while it is open | `Ctrl+M` or the mic button |
| Choose, open, hide | `↑` `↓`, `Enter`, `Esc` |

Type or say what you remember. A few phrases are actions instead of searches:
"open", "open the second one", "only screenshots" (or files, history,
bookmarks), "show everything", "settings", "clear search" and "close".

Voice is push-to-talk: the microphone is on only after you ask, and stops when
you pause. Speech is transcribed on your computer by faster-whisper; audio is
never saved or sent. The first use downloads the speech model (`base.en`, about
150 MB). Set `FINDTHAT_WHISPER_MODEL`, `FINDTHAT_HOTKEY` or
`FINDTHAT_VOICE_HOTKEY` in `.env` to change the model or shortcuts.

On macOS, hotkeys need Accessibility permission for the terminal that starts the
app. On Linux, global hotkeys need X11.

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
its keyword index and entity links in the same SQLite file, and its vector
in `data/vectors/`, all under `data/` on your machine.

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
2. **Find candidates** from three indexes, never by reading every item: the
   200 nearest items by meaning (exact, in memory), up to 500 items with a
   keyword (SQLite FTS5), and items linked to an entity the query names
   (a technology, site, name, tag or colour; `storage/entities.py`). The
   entity links also tie one thing together across sources, e.g. a screenshot
   of a job post and the careers page ("Linked by Acme Labs").
3. **Rank** (`search/ranking.py`) with the spec's weights: meaning 55%,
   keywords 25% (rare words count more), time 15%, colours and source hints 5%.
   If nothing falls in the remembered dates, the date filter is relaxed and
   reported instead of returning nothing.
4. **Explain**: each result has reasons ("Mentions hackathon, prize",
   "Seen 2 days ago, matching “last week”") and a strength label. A document
   appears once, with its best-matching section.

Embeddings come from the local Model2Vec model `minishlab/potion-base-8M`
(about 30 MB, downloaded on first use, then offline). It is static, so turning
a query into a vector takes about a millisecond and needs no torch. For the
heavier `all-MiniLM-L6-v2`, `pip install sentence-transformers` and set
`FINDTHAT_EMBEDDER=minilm`. If no model can be loaded, a weaker built-in
hashing embedder keeps search working; tests use it on purpose
(`FINDTHAT_EMBEDDER=hash`). Each model keeps its own vectors, so switching
re-embeds once.

### Speed

Measured with `python scripts/bench.py` (20 labelled queries; the right items
hidden among generated filler that uses the same words; full table in
[docs/benchmark.md](docs/benchmark.md)). Times include turning the query into
a vector.

| Search at 10,000 items | Typical (P50) | Slowest 5% (P95) | Right item in top 5 |
|---|---:|---:|---:|
| Before (every item scanned, hashing embedder) | 248 ms | 357 ms | 20/20 |
| Now, hashing embedder | 5.5 ms | 15 ms | 20/20 |
| Now, Model2Vec (default) | 5.5 ms | 17 ms | 20/20 |
| Now, MiniLM | 78 ms | 136 ms | 20/20 |

The model loads in 0.8 s (MiniLM: 4.8 s). What makes it fast:

* candidates come from indexes, so only a few hundred items are loaded and scored;
* items found by keywords reuse their stored vectors instead of being embedded during the search;
* vectors sit in one NumPy matrix in memory: exact, and a few ms at 10,000 items.
  ChromaDB is still supported with `SearchEngine("data", prefer_chroma=True)`;
* repeated queries reuse their vector (cache of 256);
* SQLite runs in WAL mode, so the watcher can write while the app searches.

With the user's consent, the watcher indexes new screenshots with local OCR at
once and asks Gemini for a description in the background (`search/enrich.py`),
so a screenshot is searchable in about a second. Replies are cached by image
hash, so an image is never sent twice.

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
| Storage and search | `SearchEngine.index(items)` and `SearchEngine.remove(ids)` | Connected as `Watcher(folders, on_index=engine.index, on_remove=engine.remove)`. Every source arrives as the same `Item`, so search needs nothing source-specific. With consent, `enrich=enricher.submit` adds Gemini descriptions to screenshots in the background. |
| Streamlit app (to do) | asks the user for folders and screenshot consent | Starts `watcher.start()` once (e.g. in `st.cache_resource`), shows `ScanReport` errors and warnings, and calls `watcher.forget(path)` when a user removes a file's result. |

Uploads made in the app go to the same functions, so an uploaded file and a
watched file produce identical items.

