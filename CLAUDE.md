# FindThat

Local-first personal search over screenshots, documents, browser history and
bookmarks. Hackathon MVP: one pull request per feature, owners in README.md.

## Layout
- `storage/models.py`: the `Item` every source returns. Change it only with care: all sources and the index depend on it.
- `ingestion/`: one module per source; each returns `list[Item]` and stores nothing.
- `storage/database.py` (SQLite, source of truth, plus the FTS5 keyword index, entity links and vision cache), `storage/entities.py` (rule-based entity extraction) and `storage/vector_store.py` (NumPy in memory by default, ChromaDB optional).
- `search/`: `query_parser` (offline rules) → `retrieval.SearchEngine` (index, remove, search; candidates from vectors, FTS5, entity links and CLIP picture vectors, never a scan of every item; RRF, optional rerank, relevance gate, per-stage `timings`) → `ranking` (weights 0.55/0.25/0.15/0.05 from the spec). `vision` (local CLIP vectors and labels for screenshots), `rerank` (RRF and the cross-encoder; off for results unless `FINDTHAT_RERANK=1`), `embeddings` (Model2Vec default), `enrich` (background Gemini descriptions for screenshots), `voice` (local Whisper speech to text; recordings stay in memory).
- `scripts/e2e_smoke.py`: the whole flow with the real models (watcher → index → searches, edits, deletes, voice); `tests/test_end_to_end.py` is the offline version.
- `scripts/bench.py`: search latency and quality benchmark (Hit@5, MRR, Precision@5, per query kind) over the labelled cases in `scripts/bench_cases.py`; results in `docs/benchmark.md`.
- `app.py` (Streamlit page, drawing only) and `app_support.py` (imports, demo data, open/preview; tested in `tests/test_app.py` with Streamlit's AppTest). Launchers: `run.bat`, `run.command`, `run.sh`.
- `desktop/`: hotkey-summoned PySide6 app with push-to-talk voice (`python -m desktop`); `window.py` is the search bar, `commands.py` separates spoken actions from searches. Tested in `tests/test_desktop.py`. `webview.py` subclasses the window with the record-room page in `desktop/web/` (Qt WebEngine, `findthat://` scheme, web channel bridge; design in `DESIGN.md`), tested in `tests/test_webview.py`.
- `extension/`: Chrome MV3 extension that exports history and bookmarks as JSON.

## Conventions
- Run `pytest` before every PR; GitHub Actions also runs it on every pull request (`.github/workflows/tests.yml`). Tests must work offline: search tests use `FINDTHAT_EMBEDDER=hash`, and `tests/conftest.py` turns the CLIP and reranker models off (fakes in `tests/test_rag.py`).
- Item ids are stable per source (URL hash, file-content hash) so re-imports update rather than duplicate.
- Privacy: nothing leaves the machine unless the user passed explicit consent (`consent=True`). Never commit `data/`, `.env` or real exports; demo data uses example domains.
- Timestamps are naive local ISO strings (`Item.timestamp`).
- New dependencies go in `requirements.txt` in the same PR.
