"""End to end, offline: a real folder with a PDF, a Word file, a text note, a
photo with no text and a Chrome export goes through the watcher into the
search engine, and the searches a person would type find the right thing.
The image model, OCR and Gemini are fakes; everything else is the real code."""

import json
import os
from datetime import datetime

import docx
import pymupdf
import pytest
from PIL import Image

import ingestion.screenshots as screenshots
from ingestion.watcher import Watcher
from search.answer import answer_question
from search.retrieval import SearchEngine
from tests.test_rag import FakeImageModel


def _ms(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp() * 1000


def _bump(path):
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Documents"
    root.mkdir()
    pdf = pymupdf.open()
    pdf.new_page().insert_textbox(pymupdf.Rect(50, 50, 545, 790),
                                  "Linear regression on housing prices. Mean squared error.", fontsize=11)
    pdf.save(root / "regression_notes.pdf")
    word = docx.Document()
    word.add_paragraph("Schengen visa appointment on 14 January. Bring passport photos and bank statements.")
    word.save(root / "travel_checklist.docx")
    (root / "stew.txt").write_text("Lentil stew: onions, cumin, two cups of red lentils, simmer 25 minutes.")
    Image.new("RGB", (640, 480), (90, 60, 30)).save(root / "IMG_coffee_2031.jpg")
    (root / "findthat-export-2026-12-18.json").write_text(json.dumps({"history": [
        {"url": "https://devfolio.example.com/hackathons/build-for-bharat",
         "title": "Build for Bharat Hackathon — ₹50,000 prize pool",
         "lastVisitTime": _ms("2026-12-16T20:00:00"), "visitCount": 4},
    ]}))
    return root


@pytest.fixture
def world(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(screenshots, "local_ocr", lambda image: "")  # a photo has no text
    images = FakeImageModel()
    engine = SearchEngine(None, image_model=images, reranker=None, background_backfill=False)
    watcher = Watcher([folder], on_index=engine.index, on_remove=engine.remove,
                      state_path=tmp_path / "state.json", settle_seconds=0)
    report = watcher.scan()
    assert not report.errors, report.errors
    return engine, watcher, images


def _top(engine, query):
    response = engine.search(query)
    return [r.item.title for r in response.results], response


@pytest.mark.parametrize("query, expected", [
    ("I have an image with coffee on it", "IMG_coffee_2031"),
    ("regression housing pdf", "regression_notes.pdf"),
    ("when is my visa appointment", "travel_checklist.docx"),
    ("lentil recipe", "stew.txt"),
    ("hackathon prize I saw in chrome", "Build for Bharat Hackathon — ₹50,000 prize pool"),
])
def test_every_source_is_found_by_what_you_remember(world, query, expected):
    engine, _, _ = world
    titles, _ = _top(engine, query)
    assert titles and titles[0] == expected


def test_web_results_keep_a_link_to_open(world):
    engine, _, _ = world
    _, response = _top(engine, "hackathon prize I saw in chrome")
    assert response.results[0].item.original_reference.startswith("https://devfolio.example.com/")


def test_the_photo_was_seen_and_labelled(world):
    engine, _, images = world
    assert any(str(p).endswith("IMG_coffee_2031.jpg") for p in images.encoded)
    _, response = _top(engine, "photo of coffee")
    top = response.results[0]
    assert "coffee" in top.item.tags
    assert any("Picture shows coffee" in r for r in top.reasons)


def test_editing_and_deleting_files_changes_what_is_found(world, folder):
    engine, watcher, _ = world
    note = folder / "stew.txt"
    note.write_text("Mango lassi: yoghurt, mango pulp, cardamom.")
    _bump(note)
    watcher.scan()
    assert _top(engine, "mango lassi")[0][:1] == ["stew.txt"]
    assert "stew.txt" not in _top(engine, "lentil recipe")[0]

    (folder / "travel_checklist.docx").unlink()
    watcher.scan()
    assert "travel_checklist.docx" not in _top(engine, "visa appointment")[0]


def test_nonsense_finds_nothing_but_offers_the_closest(world):
    engine, _, _ = world
    titles, response = _top(engine, "xylophone repair manual")
    assert titles == [] and len(response.hidden) <= 3


def test_answers_need_consent_and_cite_their_sources(world):
    engine, _, _ = world
    question = "when is my visa appointment?"
    results = engine.search(question).results
    sent = []

    def gemini(prompt):
        sent.append(prompt)
        return "Your Schengen visa appointment is on 14 January [1]."

    assert answer_question(question, results, consent=False, generate=gemini) is None
    assert sent == []
    answer = answer_question(question, results, consent=True, generate=gemini)
    assert answer.found and answer.cited == [1]
    assert answer.sources[0].item.title == "travel_checklist.docx"
    assert "bank statements" in sent[0] and "IMG_coffee" not in sent[0]
