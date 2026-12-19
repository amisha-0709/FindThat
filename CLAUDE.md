# FindThat

Local-first personal search over screenshots, documents, browser history and
bookmarks. Hackathon MVP: one pull request per feature, owners in README.md.

## Layout
- `storage/models.py`: the `Item` every source returns. Change it only with care: all sources and the index depend on it.
- `ingestion/`: one module per source; each returns `list[Item]` and stores nothing.
- `storage/database.py` (SQLite, source of truth) and `storage/vector_store.py` (ChromaDB, NumPy fallback).
- `search/`: `query_parser` (offline rules) → `retrieval.SearchEngine` (index, remove, search) → `ranking` (weights 0.55/0.25/0.15/0.05 from the spec).
- `app.py` (Streamlit page, drawing only) and `app_support.py` (imports, demo data, open/preview; tested in `tests/test_app.py` with Streamlit's AppTest). Launchers: `run.bat`, `run.command`, `run.sh`.
- `desktop/`: hotkey-summoned PySide6 app with push-to-talk voice (`python -m desktop`); `window.py` is the search bar, `commands.py` separates spoken actions from searches. Tested in `tests/test_desktop.py`.
- `extension/`: Chrome MV3 extension that exports history and bookmarks as JSON.

## Conventions
- Run `pytest` before every PR. Tests must work offline: search tests use `FINDTHAT_EMBEDDER=hash`.
- Item ids are stable per source (URL hash, file-content hash) so re-imports update rather than duplicate.
- Privacy: nothing leaves the machine unless the user passed explicit consent (`consent=True`). Never commit `data/`, `.env` or real exports; demo data uses example domains.
- Timestamps are naive local ISO strings (`Item.timestamp`).
- New dependencies go in `requirements.txt` in the same PR.
