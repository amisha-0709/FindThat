"""The local app: import helpers, and the Streamlit page driven headlessly."""

from pathlib import Path

import pytest
from PIL import Image

import app_support
from app_support import import_upload, load_demo, meta_line, open_original, preview
from search import embeddings
from search.retrieval import SearchEngine
from storage.models import Item

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("FINDTHAT_EMBEDDER", "hash")
    embeddings.get_embedder.cache_clear()
    monkeypatch.chdir(tmp_path)  # uploads land in tmp_path/data, not the repo
    yield
    embeddings.get_embedder.cache_clear()


@pytest.fixture
def engine():
    return SearchEngine(None, prefer_chroma=False)


def test_load_demo_indexes_every_sample(engine):
    report = load_demo(engine)
    assert not report.errors
    assert report.files == 5
    counts = engine.counts()
    assert counts["history"] == 8 and counts["bookmark"] == 4 and counts["file"] == 3


def test_import_routes_each_kind_and_reports_bad_files(engine, monkeypatch):
    chrome = (ROOT / "demo_data" / "sample_bookmarks_export.json").read_bytes()
    assert import_upload(engine, "findthat-export.json", chrome).indexed == 4
    assert import_upload(engine, "notes.txt", b"Ideas for the agentic hackathon demo").indexed == 1

    monkeypatch.setattr(app_support, "process_screenshots",
                        lambda paths, consent: _fake_screenshots(paths, consent))
    img = _png()
    rep = import_upload(engine, "../../evil name.png", img, screenshot_consent=False)
    assert rep.indexed == 1
    saved = list(Path("data/screenshots").rglob("*.png"))
    assert len(saved) == 1 and saved[0].name == "evil name.png"  # no path escape

    for name, data in [("x.json", b"{}"), ("x.exe", b"MZ"), ("empty.txt", b"")]:
        rep = import_upload(engine, name, data)
        assert rep.indexed == 0 and name in rep.errors


def test_screenshot_consent_is_passed_through(engine, monkeypatch):
    seen = {}
    monkeypatch.setattr(app_support, "process_screenshots",
                        lambda paths, consent: _fake_screenshots(paths, consent, seen))
    import_upload(engine, "a.png", _png(), screenshot_consent=False)
    assert seen["consent"] is False


def test_preview_and_meta_line():
    long = Item(source_type="file", title="r.pdf", content="word " * 200, location="page 3",
                timestamp="2026-12-18T10:00:00")
    assert preview(long).endswith("…") and len(preview(long)) <= 260
    hist = Item(source_type="history", title="t", content="example jobs",
                description="Visited 2 times on example.com")
    assert preview(hist) == "Visited 2 times on example.com"
    from datetime import datetime
    assert meta_line(long, now=datetime(2026, 12, 20)) == "Document · 2 days ago · page 3"


def test_open_original_never_opens_links_or_missing_files():
    assert open_original("https://example.com") is False
    assert open_original("/no/such/file.pdf") is False


def test_page_searches_filters_and_removes(tmp_path):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception
    assert any("memory is empty" in i.value for i in at.info)

    next(b for b in at.button if b.label == "Load sample data").click().run()
    assert [m.value for m in at.metric] == ["0", "3", "8", "4"]

    at.text_input[0].input("hackathon prize").run()
    assert not at.exception
    page = " ".join(m.value for m in at.markdown)
    assert "Build for Bharat Hackathon" in page and "Why: Mentions hackathon" in page

    remove = [b for b in at.button if b.label == "Remove"]
    remove[0].click().run()
    assert sum(int(m.value) for m in at.metric) == 14


def _png() -> bytes:
    import io
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "purple").save(buf, format="PNG")
    return buf.getvalue()


def _fake_screenshots(paths, consent, seen=None):
    from ingestion.screenshots import ScreenshotResult
    if seen is not None:
        seen["consent"] = consent
    p = Path(list(paths)[0])
    return ScreenshotResult(items=[Item(source_type="screenshot", title=p.stem,
                                        content="purple pricing page", original_reference=str(p))])
