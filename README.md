# FindThat.

**Your personal search engine for digital memory.**
Find what you remember, even when you don't remember where you saw it.

FindThat is one natural-language search across your screenshots, documents,
browser history and bookmarks. You search by what you remember ("that purple
project management website I saw last week"), not by file name or exact keywords.

## Status

Hackathon MVP, built feature by feature, one pull request per feature:

| Feature | Folder | Status |
|---|---|---|
| Common item schema | `storage/models.py` | ✅ in `main` |
| Chrome history and bookmarks | `extension/`, `ingestion/history.py`, `ingestion/bookmarks.py` | in progress |
| Screenshot intelligence | `ingestion/screenshots.py` | to do |
| Document ingestion (PDF, DOCX, TXT) | `ingestion/documents.py` | to do |
| Storage (SQLite + ChromaDB) | `storage/` | to do |
| Hybrid search and ranking | `search/` | to do |
| Streamlit interface | `app.py` | to do |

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
