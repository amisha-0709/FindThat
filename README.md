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
| Bookmarks and history | Chrome API | Amisha | `extension/`, `ingestion/history.py`, `ingestion/bookmarks.py`, `ingestion/chrome_import.py` | ✅ in review |
| Screenshots | OCR + vision | Manish | `ingestion/screenshots.py` | ✅ in `main` |
| Files (PDF, DOCX, TXT) | Text extraction | Justin | `ingestion/documents.py` | to do |

Shared parts:

| Part | Folder | Status |
|---|---|---|
| Common item schema | `storage/models.py` | ✅ in `main` |
| Storage (SQLite + ChromaDB) | `storage/` | to do |
| Hybrid search and ranking | `search/` | to do |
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
