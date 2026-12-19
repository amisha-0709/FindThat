"""The record-shelf window: the page in desktop/web/ talking to SearchWindow's logic.

These load the real page in Qt's web view (offscreen) and read what it shows."""

import json
import os
import threading
from concurrent.futures import Future
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWebEngineWidgets")

# Must be imported before any QApplication exists (it registers findthat://).
from desktop import webview  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app_support import load_demo  # noqa: E402
from desktop.library import Library  # noqa: E402
from desktop.voice import SAMPLE_RATE  # noqa: E402
from search import embeddings  # noqa: E402
from search.ranking import Scored  # noqa: E402
from search.retrieval import SearchEngine  # noqa: E402
from storage.models import Item  # noqa: E402

pytestmark = pytest.mark.skipif(not webview.register_scheme(),
                                reason="a QApplication was created before the web view was set up")


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("FINDTHAT_EMBEDDER", "hash")
    embeddings.get_embedder.cache_clear()
    monkeypatch.chdir(tmp_path)
    yield
    embeddings.get_embedder.cache_clear()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class FakeRecorder:
    def __init__(self):
        self.recording = False
        self.finished = threading.Event()

    def start(self):
        self.recording = True

    def stop(self):
        self.recording = False
        return np.zeros(SAMPLE_RATE, dtype=np.float32)


class FakeTranscriber:
    loaded = True
    text = ""

    def transcribe(self, audio):
        return self.text


def run_now(work, done):
    future = Future()
    try:
        future.set_result(work())
    except Exception as exc:
        future.set_exception(exc)
    done(future)


def wait_for(condition, seconds=15.0):
    loop = QEventLoop()
    timer = QTimer(interval=25)
    timer.timeout.connect(lambda: condition() and loop.quit())
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    timer.start()
    if not condition():
        loop.exec()
    timer.stop()
    return condition()


def js(window, code):
    box = {}
    loop = QEventLoop()
    window.page.runJavaScript(code, 0, lambda value: (box.setdefault("value", value), loop.quit()))
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    return box.get("value")


@pytest.fixture
def library(tmp_path):
    lib = Library(SearchEngine(None, prefer_chroma=False), data_dir=tmp_path)
    load_demo(lib.engine)
    yield lib
    lib.close()


@pytest.fixture
def window(qapp, library):
    opened = []
    win = webview.WebSearchWindow(recorder=FakeRecorder(), transcriber=FakeTranscriber(),
                                  opener=lambda url: opened.append(url) or True, runner=run_now)
    win.opened = opened
    win.hide_on_blur = False
    win.summon()
    assert wait_for(lambda: win._ready), "the page never loaded"
    win.set_library(library)
    yield win
    win.close()
    win.dispose()


def search(window, text):
    window.bridge.typed(text)
    window.search_now()
    count = len(window.results)
    assert wait_for(lambda: js(window, "document.querySelectorAll('.spine:not(.ghost-spine)').length") == count)


def test_results_go_on_the_shelf_and_the_best_is_pulled_out(window):
    assert js(window, "document.getElementById('win').dataset.state") == "idle"
    search(window, "hackathon")
    assert len(window.results) > 2
    assert js(window, "document.getElementById('win').dataset.state") == "results"
    best = window.results[0].item.title.split()[0]
    assert wait_for(lambda: best in (js(window, "document.getElementById('title').textContent") or ""))
    reasons = json.loads(js(window, "JSON.stringify([...document.querySelectorAll('#reasons li')].map(li => li.textContent))"))
    assert reasons == (window.results[0].reasons or ["Close in meaning to what you typed"])
    assert "memories" in js(window, "document.getElementById('count').textContent")


def test_keys_choose_and_enter_opens_what_is_pulled_out(window):
    search(window, "hackathon")
    window.bridge.key("down")
    assert window.list.currentRow() == 1
    second = window.results[1].item.title.split()[0]
    assert wait_for(lambda: second in (js(window, "document.getElementById('title').textContent") or ""))
    assert js(window, "document.querySelector('.spine.picked') === document.querySelectorAll('.spine')[1]")

    window.bridge.key("enter")
    assert window.opened == [window.results[1].item.original_reference] or not window.isVisible()


def test_clicking_a_spine_and_open_button(window):
    search(window, "hackathon")
    js(window, "document.querySelectorAll('.spine')[2].click()")
    assert wait_for(lambda: window.list.currentRow() == 2)
    web = [i for i, hit in enumerate(window.results) if hit.item.original_reference.startswith("http")]
    js(window, f"document.querySelectorAll('.spine')[{web[0]}].click()")
    assert wait_for(lambda: window.list.currentRow() == web[0])
    js(window, "document.getElementById('open').click()")
    assert wait_for(lambda: window.opened == [window.results[web[0]].item.original_reference])
    assert not window.isVisible()


def test_typed_commands_and_source_chips(window):
    search(window, "hackathon")
    js(window, "document.querySelector('#chips [data-source=bookmark]').click()")
    assert wait_for(lambda: window._source == "bookmark")
    assert {hit.item.source_type for hit in window.results} <= {"bookmark"}
    assert js(window, "document.querySelector('#chips [data-source=bookmark]').getAttribute('aria-pressed')") == "true"

    window.open_url = lambda url: False  # keep the window up
    window.bridge.typed("show everything")
    window.bridge.key("enter")
    assert window._source is None
    assert wait_for(lambda: js(window, "document.getElementById('q').value") == "hackathon")


def test_voice_shows_listening_then_searches(window):
    window.transcriber.text = "that job posting needing LangGraph."
    window.bridge.voice()
    assert wait_for(lambda: js(window, "document.getElementById('win').dataset.voice") == "on")
    window.bridge.voice()
    assert window.input.text() == "that job posting needing LangGraph"
    assert wait_for(lambda: js(window, "document.getElementById('q').value") == window.input.text())
    assert js(window, "document.getElementById('win').dataset.voice") == "off"
    assert "LangGraph" in window.results[0].item.search_text()

    window.bridge.voice()
    window.bridge.escape()
    assert not window.recorder.recording and window.isVisible()


def test_titles_are_text_and_the_page_never_navigates(window, library):
    library.engine.index([Item(id="evil", source_type="history", title="<img src=x onerror=alert(1)> zebra",
                               content="zebra", original_reference="javascript:alert(1)")])
    search(window, "zebra")
    assert window.results[0].item.id == "evil"
    assert wait_for(lambda: "<img" in (js(window, "document.getElementById('title').textContent") or ""))
    assert js(window, "document.querySelectorAll('#pulled img, .spine img').length") == 0
    window.open_result()
    assert not window.opened and window.isVisible()

    js(window, "location.href = 'https://example.com/'")
    wait_for(lambda: False, 0.5)
    assert window.page.url().toString() == webview.PAGE_URL


def test_screenshot_pictures_are_served_only_for_current_results(window, library, tmp_path):
    picture = tmp_path / "shot.png"
    Image.new("RGB", (900, 600), "purple").save(picture)
    library.engine.index([Item(id="shot", source_type="screenshot", title="Purple quokka screenshot",
                               content="purple quokka", original_reference=str(picture))])
    search(window, "purple quokka")
    assert window.results[0].item.id == "shot"
    data = window.picture_bytes("shot", 420, 420)
    assert data and data[:2] == b"\xff\xd8"  # a JPEG
    assert window.picture_bytes("not-a-result", 420, 420) is None
    assert wait_for(lambda: js(window, "(document.querySelector('#deck img') || {}).naturalWidth || 0") > 0)


def test_empty_index_offers_settings(qapp, tmp_path):
    lib = Library(SearchEngine(None, prefer_chroma=False), data_dir=tmp_path)
    win = webview.WebSearchWindow(recorder=FakeRecorder(), transcriber=FakeTranscriber(), runner=run_now)
    opened = []
    win.on_settings = lambda: opened.append(True)
    win.hide_on_blur = False
    win.summon()
    assert wait_for(lambda: win._ready)
    assert js(win, "document.getElementById('win').dataset.state") == "loading"
    win.set_library(lib)
    assert wait_for(lambda: js(win, "document.getElementById('win').dataset.state") == "empty")
    js(win, "document.querySelector('#examples button').click()")
    assert wait_for(lambda: opened == [True])
    win.close()
    win.dispose()
    lib.close()


def test_result_for_page_describes_each_kind(tmp_path):
    doc = tmp_path / "notes.docx"
    doc.write_bytes(b"x")
    file_hit = Scored(Item(source_type="file", title="Team  notes", content="Day 1 plan",
                           original_reference=str(doc), location="page 2"), 0.6, {}, ["Mentions plan"])
    page = webview.result_for_page(file_hit)
    assert page["title"] == "Team notes" and page["ext"] == "DOCX" and page["where"] == "page 2"
    assert page["folder"].endswith(tmp_path.name) and not page["web"] and not page["picture"]
    assert page["kind"] == "doc"

    web_hit = Scored(Item(source_type="bookmark", title="Rules", description="Judging",
                          original_reference="https://buildweek.example.org/rules"), 0.4, {})
    page = webview.result_for_page(web_hit)
    assert page["web"] and page["site"] == "buildweek.example.org" and page["folder"] == ""
    assert page["kind"] == "web"
    song = Scored(Item(source_type="file", title="Pitch music", original_reference=str(tmp_path / "pitch.mp3")), 0.3, {})
    shot = Scored(Item(source_type="screenshot", title="Receipt", original_reference=str(tmp_path / "r.png")), 0.3, {})
    assert webview.result_for_page(song)["kind"] == "audio" and webview.result_for_page(shot)["kind"] == "image"
    assert webview.short_folder(Path.home() / "Downloads") == "~/Downloads"


def test_turntable_is_the_microphone_and_the_cd_opens_the_glass_box(window):
    window.transcriber.text = "hackathon"
    js(window, "document.getElementById('mic').click()")
    assert wait_for(lambda: window.recorder.recording)
    assert wait_for(lambda: js(window, "document.getElementById('win').dataset.voice") == "on")
    js(window, "document.getElementById('mic').click()")
    assert wait_for(lambda: window.input.text() == "hackathon" and window.results)

    assert js(window, "document.getElementById('win').classList.contains('typing')") is False
    js(window, "document.getElementById('cdbox').click()")
    assert js(window, "document.getElementById('win').classList.contains('typing')") is True
    assert js(window, "document.activeElement.id") == "q"
    # Esc closes the glass box first; the window stays.
    js(window, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
    assert js(window, "document.getElementById('win').classList.contains('typing')") is False
    assert window.isVisible()
    js(window, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))")
    assert wait_for(lambda: not window.isVisible())


def test_typing_anywhere_opens_the_glass_box(window):
    js(window, "document.getElementById('win').focus();"
               "document.getElementById('win').dispatchEvent(new KeyboardEvent('keydown', {key: 'h', bubbles: true}))")
    assert js(window, "document.getElementById('win').classList.contains('typing')") is True
    assert js(window, "document.activeElement.id") == "q"


def test_the_room_fonts_load_from_the_app(window):
    loaded = "[...document.fonts].filter(f => f.status === 'loaded').map(f => f.family.replaceAll('\"', ''))"
    assert wait_for(lambda: {"Manrope", "JetBrains Mono"} <= set(json.loads(js(window, f"JSON.stringify({loaded})"))))
