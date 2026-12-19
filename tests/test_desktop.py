"""The desktop app: commands, hotkey parsing, voice end-of-speech, and the search
window driven off screen with a fake microphone and speech model."""

import os
import threading
from concurrent.futures import Future

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PIL import Image  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from app_support import load_demo  # noqa: E402
from desktop.commands import Command, could_become_command, parse_command  # noqa: E402
from desktop.hotkey import parse_hotkey  # noqa: E402
from desktop.library import Library  # noqa: E402
from desktop.settings import SettingsDialog, import_files  # noqa: E402
from desktop.voice import SAMPLE_RATE, Endpointer, VoiceError  # noqa: E402
from desktop.window import SearchWindow  # noqa: E402
from search import embeddings  # noqa: E402
from search.retrieval import SearchEngine  # noqa: E402
from storage.models import Item  # noqa: E402

QUERY = "that job posting needing LangGraph"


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


@pytest.fixture
def library(tmp_path):
    lib = Library(SearchEngine(None, prefer_chroma=False), data_dir=tmp_path)
    load_demo(lib.engine)
    yield lib
    lib.close()


class FakeRecorder:
    def __init__(self, fail=False):
        self.recording, self.fail = False, fail
        self.finished = threading.Event()

    def start(self):
        if self.fail:
            raise VoiceError("No microphone.")
        self.recording = True
        self.finished.clear()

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


@pytest.fixture
def window(qapp, library):
    opened = []
    win = SearchWindow(recorder=FakeRecorder(), transcriber=FakeTranscriber(),
                       opener=lambda url: opened.append(url) or True, runner=run_now)
    win.opened = opened
    win.hide_on_blur = False
    win.set_library(library)
    win.summon()
    yield win
    win.close()


def speak(window, text):
    window.transcriber.text = text
    window.toggle_voice()  # start
    window.toggle_voice()  # stop and transcribe


def type_and_enter(window, text):
    window.input.selectAll()
    QTest.keyClicks(window.input, text)
    QTest.keyClick(window.input, Qt.Key.Key_Return)


@pytest.mark.parametrize("said, command", [
    ("Open.", Command("open")),
    ("Open the second one.", Command("open", 1)),
    ("open number 3", Command("open", 2)),
    ("Open the last result", Command("open", -1)),
    ("Okay, only screenshots please.", Command("filter", "screenshot")),
    ("Show me only my bookmarks", Command("filter", "bookmark")),
    ("show everything", Command("filter")),
    ("Hey FindThat, close", Command("hide")),
    ("Open settings", Command("settings")),
    ("clear the search", Command("clear")),
])
def test_commands(said, command):
    assert parse_command(said) == command


@pytest.mark.parametrize("text", [
    "open source screenshot tool", "history of jazz", "the settings page I saw",
    "screenshots from last week", QUERY,
])
def test_searches_are_not_commands(text):
    assert parse_command(text) is None


def test_half_typed_commands_hold_the_results():
    assert all(map(could_become_command, ["o", "open the sec", "only scr", "close"]))
    assert not any(map(could_become_command, ["", "open source", "hackathon"]))


def test_parse_hotkey():
    assert parse_hotkey("ctrl+shift+space") == (0x0002 | 0x0004, 0x20)
    assert parse_hotkey("Ctrl+Alt+F") == (0x0002 | 0x0001, ord("F"))
    for bad in ("space", "hyper+a", "ctrl+enter"):
        with pytest.raises(ValueError):
            parse_hotkey(bad)


def test_recording_ends_after_a_pause_or_when_nothing_is_said():
    tenth = SAMPLE_RATE // 10
    loud, quiet = np.full(tenth, 0.1), np.zeros(tenth)

    def blocks_until_stop(*parts):
        endpointer, n = Endpointer(), 0
        for block, count in parts:
            for _ in range(count):
                n += 1
                if endpointer.feed(block):
                    return n
        return None

    assert blocks_until_stop((quiet, 100)) in range(60, 62)
    assert blocks_until_stop((quiet, 20), (loud, 10), (quiet, 100)) in range(45, 47)
    assert blocks_until_stop((loud, 500)) in range(200, 202)


def test_typing_searches_and_enter_opens_the_top_result(window):
    type_and_enter(window, QUERY)  # Enter arrives before the typing delay
    assert window.results and "LangGraph" in window.results[0].item.search_text()
    assert not window.opened
    QTest.keyClick(window.input, Qt.Key.Key_Return)
    assert window.opened == [window.results[0].item.original_reference]
    assert not window.isVisible()


def test_arrows_choose_and_typed_commands_act_on_what_is_shown(window):
    window.heard("hackathon")
    shown = [hit.item.id for hit in window.results]
    assert len(shown) > 1
    QTest.keyClick(window.input, Qt.Key.Key_Down)
    assert window.list.currentRow() == 1 and window.title.text() == window.results[1].item.title

    window.open_url = lambda url: False  # keep the window up
    type_and_enter(window, "open the second one")
    assert [hit.item.id for hit in window.results] == shown  # not searched for
    assert window.input.text() == "hackathon"


def test_voice_searches_then_filters_and_opens(window):
    speak(window, QUERY + ".")
    assert window.input.text() == QUERY and window.results
    speak(window, "Only bookmarks.")
    assert window.input.text() == QUERY
    assert {h.item.source_type for h in window.results} <= {"bookmark"}
    assert window.chips.checkedButton().text() == "Bookmarks"
    speak(window, "show everything")
    speak(window, "open the first one")
    assert len(window.opened) == 1


def test_escape_and_hiding_turn_the_microphone_off(window):
    window.toggle_voice()
    assert window.recorder.recording
    window.escape()
    assert not window.recorder.recording and window.isVisible()
    window.toggle_voice()
    window.hide()
    assert not window.recorder.recording


def test_close_button_hides_the_window(window):
    close = next(b for b in window.findChildren(QPushButton) if b.text() == "✕")
    QTest.mouseClick(close, Qt.MouseButton.LeftButton)
    assert not window.isVisible()


def test_cancelled_transcription_is_ignored(window):
    pending = []
    window.run = lambda work, done: pending.append((work, done))
    window.transcriber.text = "close"
    window.toggle_voice()
    window.toggle_voice()
    window.cancel_voice()
    run_now(*pending[0])
    assert window.isVisible()


def test_no_microphone_and_silence_are_explained(window):
    speak(window, "")
    assert "Didn't catch" in window.status.text()
    window.recorder.fail = True
    window.toggle_voice()
    assert window.status.text() == "No microphone."


def test_page_text_is_never_rendered_and_odd_links_never_opened(window, library):
    library.engine.index([Item(id="evil", source_type="history", title="<img src=x> zebra",
                               content="zebra", original_reference="javascript:alert(1)")])
    window.heard("zebra")
    assert window.results[0].item.id == "evil"
    assert window.title.textFormat() == Qt.TextFormat.PlainText
    window.open_result()
    assert not window.opened and window.isVisible()


def test_remove_drops_the_result(window):
    window.heard(QUERY)
    first = window.results[0].item.id
    window.remove_result()
    assert first not in [hit.item.id for hit in window.results]


def test_library_remembers_folders_and_consent(library, tmp_path):
    assert library.consent is False
    assert not library.start_watching([str(tmp_path / "missing")])
    folder = tmp_path / "watched"
    folder.mkdir()
    assert library.start_watching([str(folder)])
    library.consent = True
    assert library.watching and library.consent and library.folders == [str(folder)]
    library.delete_everything()
    assert not library.watching and not sum(library.engine.counts().values())


def test_import_files_reports_unreadable_ones(library, tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("purple giraffe meeting notes")
    report = import_files(library, [str(note), str(tmp_path / "gone.txt")], consent=False)
    assert report.indexed == 1 and "gone.txt" in report.errors


def test_settings_loads_samples_watches_and_saves_exclusions(qapp, tmp_path, monkeypatch):
    lib = Library(SearchEngine(None, prefer_chroma=False), data_dir=tmp_path)
    folder = tmp_path / "watched"
    folder.mkdir()
    dialog = SettingsDialog(lib, run_now)
    dialog.load_samples()
    assert sum(lib.engine.counts().values()) and "Indexed" in dialog.message.text()
    dialog.folders.setPlainText(str(folder))
    dialog.toggle_watching()
    assert lib.watching and dialog.watch_button.text() == "Stop watching"
    dialog.toggle_watching()
    assert not lib.watching
    dialog.exclusions.setPlainText("*acmelabs*")
    dialog.save_exclusions()
    assert lib.engine.exclusions == ["*acmelabs*"] and "Removed" in dialog.message.text()


def test_search_runs_off_the_interface_thread(qapp, library):
    win = SearchWindow(recorder=FakeRecorder(), transcriber=FakeTranscriber())
    win.set_library(library)
    win.input.setText(QUERY)
    win.search_now()
    for _ in range(100):
        if win.results:
            break
        QTest.qWait(20)
    assert win.results


def test_detail_shows_a_clickable_link_and_related_items(window, monkeypatch):
    import desktop.window as dw
    files = []
    monkeypatch.setattr(dw, "open_original", lambda ref: files.append(ref) or True)
    window.heard("hackathon")
    hit = window.results[0]
    web = next(h for h in window.results if h.item.original_reference.startswith("http"))
    window.list.setCurrentRow(window.results.index(web))
    assert window.link.textFormat() == Qt.TextFormat.RichText
    assert "href='open'" in window.link.text()  # the link carries no page-supplied URL
    window.link.linkActivated.emit("open")
    assert window.opened == [web.item.original_reference]
    window.summon()
    window.list.setCurrentRow(window.results.index(hit))
    if window._related:
        window.related.linkActivated.emit("rel:0")
        assert len(window.opened) + len(files) == 2
    before = len(window.opened) + len(files)
    window.related.linkActivated.emit("rel:99")  # stale or odd links do nothing
    window.link.linkActivated.emit("javascript:alert(1)")
    assert len(window.opened) + len(files) == before


def test_link_text_from_pages_is_escaped(window, library):
    library.engine.index([Item(id="evil2", source_type="history", title="<b>zebra</b>",
                               content="zebra", original_reference="https://x.example/<script>")])
    window.heard("zebra")
    assert "<script>" not in window.link.text() and "&lt;script&gt;" in window.link.text()


def test_questions_get_an_answer_only_with_consent(window, library, monkeypatch):
    import desktop.window as dw
    from search.answer import Answer
    asked = []

    def fake_answer(question, results, consent):
        asked.append(question)
        return Answer("The prize pool is ₹50,000 [1].", sources=results[:2], cited=[1])

    monkeypatch.setattr(dw, "answer_question", fake_answer)
    files = []
    monkeypatch.setattr(dw, "open_original", lambda ref: files.append(ref) or True)
    window.heard("how big is the hackathon prize?")
    assert asked == [] and window.answer.isHidden()
    library.answer_consent = True
    window.heard("how big is the hackathon prize?")
    assert asked and not window.answer.isHidden()
    assert "href='src:1'" in window.answer.text() and "₹50,000" in window.answer.text()
    window.answer.linkActivated.emit("src:1")
    assert len(window.opened) + len(files) == 1
    window.heard("hackathon")  # not a question: no answer
    assert len(asked) == 1 and window.answer.isHidden()


def test_nothing_matching_says_so_and_offers_the_closest(window):
    window.heard("xylophone repair manual")
    assert window.status.text().startswith("Nothing matches")


@pytest.mark.parametrize("ext", ["png", "jpg", "webp"])
def test_screenshot_results_show_the_picture(window, library, tmp_path, ext):
    path = tmp_path / f"shot.{ext}"
    Image.new("RGB", (1200, 3000), (110, 60, 180)).save(path)
    library.engine.index([Item(id="shot_1", source_type="screenshot", title="zebra board",
                               content="zebra", original_reference=str(path))])
    window.heard("zebra screenshot")
    shown = window.picture.pixmap()
    assert not window.picture.isHidden() and 0 < shown.height() <= 260
    assert not window.list.item(0).icon().isNull()


def test_no_picture_for_other_results_or_missing_files(window, library, tmp_path):
    library.engine.index([Item(id="shot_2", source_type="screenshot", title="okapi board",
                               content="okapi", original_reference=str(tmp_path / "gone.png"))])
    window.heard("okapi screenshot")
    assert window.results and window.picture.isHidden()
    window.set_source(None)
    window.heard(QUERY)
    assert window.picture.isHidden()
