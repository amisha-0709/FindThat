"""The local app: import helpers, and the Streamlit page driven headlessly."""

from pathlib import Path

import pytest
from PIL import Image

import app_support
from app_support import (
    import_upload, load_demo, meta_line, open_original, preview, snippet, thumbnail,
)
from search import embeddings
from search.retrieval import SearchEngine
from storage.models import Item

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("FINDTHAT_EMBEDDER", "hash")
    embeddings.get_embedder.cache_clear()
    monkeypatch.chdir(tmp_path)  # uploads land in tmp_path/data, not the repo
    import streamlit as st
    st.cache_resource.clear()  # a fresh engine per test, not the previous test's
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
    # A page from Chrome history opens from its title in one click.
    assert "<a href='https://devfolio.example.com/hackathons/build-for-bharat' target='_blank'" in page

    remove = [b for b in at.button if b.label == "Remove from index"]
    remove[0].click().run()
    assert sum(int(m.value) for m in at.metric) == 14


def test_snippet_shows_where_the_query_word_is():
    text = "Intro words. " * 40 + "The Schengen visa appointment is on 14 January. " + "More. " * 40
    doc = Item(source_type="file", title="t.docx", content=text)
    got = snippet(doc, ["visa"])
    assert got.startswith("…") and "visa appointment" in got and len(got) <= 262
    assert snippet(doc, ["nowhere"]) == preview(doc)
    short = Item(source_type="file", title="s.txt", content="short visa note")
    assert snippet(short, ["visa"]) == "short visa note"


def test_thumbnail_is_small_and_missing_files_give_none(tmp_path):
    big = tmp_path / "big.png"
    Image.new("RGB", (2400, 1200), "purple").save(big)
    small = Image.open(__import__("io").BytesIO(thumbnail(str(big))))
    assert max(small.size) <= 480
    assert thumbnail(str(tmp_path / "gone.png")) is None


def test_cards_show_related_items_and_stage_one_results():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    next(b for b in at.button if b.label == "Load sample data").click().run()
    at.text_input[0].input("langgraph").run()
    assert not at.exception
    page = " ".join(m.value for m in at.markdown)
    assert "Related: " in page
    assert "Refining" not in " ".join(c.value for c in at.caption)  # replaced by the ranked list


def test_voice_search_fills_the_box_then_drops_the_recording(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from search import voice

    heard = []
    monkeypatch.setattr(voice, "available", lambda: True)
    monkeypatch.setattr(voice, "_model", lambda: object())
    monkeypatch.setattr(voice, "transcribe", lambda audio: heard.append(audio) or "hackathon prize")

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    next(b for b in at.button if b.label == "Load sample data").click().run()
    at.audio_input[0].set_value(("clip.wav", b"RIFF-fake-audio", "audio/wav")).run()
    assert not at.exception
    assert heard == [b"RIFF-fake-audio"]
    assert at.text_input[0].value == "hackathon prize"  # editable before it searches
    assert at.audio_input[0].value is None  # a fresh recorder: the clip is gone
    assert "Build for Bharat Hackathon" in " ".join(m.value for m in at.markdown)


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


@pytest.mark.parametrize("reply_text, shown, sources", [
    ("The prize pool is ₹50,000 [1].", "₹50,000", True),
    ("The capital of Peru is Lima.", "Not in your memory.", False),  # cites nothing
])
def test_answer_box_shows_only_answers_from_your_memory(monkeypatch, reply_text, shown, sources):
    from streamlit.testing.v1 import AppTest

    import search.answer as answer
    real = answer.answer_question
    answer._cache.clear()
    monkeypatch.setattr(answer, "answer_question",
                        lambda q, results, consent: real(q, results, consent,
                                                         generate=lambda prompt: reply_text))
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    next(b for b in at.button if b.label == "Load sample data").click().run()
    next(c for c in at.checkbox if c.label.startswith("Answer questions")).check().run()
    at.text_input[0].input("how big is the hackathon prize?").run()
    assert not at.exception
    page = " ".join(m.value for m in at.markdown)
    assert shown in page
    assert ("Sources: " in page) is sources
