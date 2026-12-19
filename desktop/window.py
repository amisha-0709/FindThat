"""The search bar: type or speak, move with the arrows, Enter to open, Esc to hide.

Titles and text come from web pages and files, so every label showing them is
plain text: Qt would otherwise render markup found in them. The few labels
with links (the source line, Related, the answer) escape every piece of page
text, and their links carry only an index ("open", "rel:2"), never a URL
taken from a page: opening still goes through the same checks as Enter.
"""

from __future__ import annotations

import html
import webbrowser
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QGuiApplication, QIcon, QImageReader, QKeySequence, QPixmap, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from app_support import is_web, meta_line, open_original, snippet
from desktop.commands import could_become_command, parse_command
from desktop.voice import Recorder, Transcriber, VoiceError
from search.answer import answer_question, is_question

SOURCES = [("All", None), ("Screenshots", "screenshot"), ("History", "history"),
           ("Files", "file"), ("Bookmarks", "bookmark")]

STYLE = """
#card { background: #FCFBFF; border: 1px solid #CFC8EC; border-radius: 14px; }
QLabel { color: #1F1B2E; }
QLineEdit { font-size: 20px; border: none; background: transparent; color: #1F1B2E; padding: 6px; }
QPushButton { background: #F1EFF8; color: #3A3541; border: none; border-radius: 9px; padding: 6px 12px; }
QPushButton:hover { background: #E6E1F6; }
QPushButton:checked { background: #6E56CF; color: white; }
QPushButton#mic[listening="true"] { background: #C93C37; color: white; }
QListWidget { border: none; background: transparent; color: #1F1B2E; outline: 0; }
QListWidget::item { padding: 8px; border-radius: 8px; }
QListWidget::item:selected { background: #E9E2FF; color: #1F1B2E; }
QScrollArea, #detail { border: none; background: transparent; }
QLabel#muted { color: #6F6E77; font-size: 12px; }
QLabel#title { font-size: 16px; font-weight: 700; }
QLabel#answer { background: #F4F1FF; border-radius: 10px; padding: 8px; }
"""



def _link_label(name: str, on_click) -> QLabel:
    """A label whose links call back with their href; text is escaped by callers."""
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setOpenExternalLinks(False)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
    label.linkActivated.connect(on_click)
    if name:
        label.setObjectName(name)
    return label


def _short(text: str, limit: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _label(name: str = "") -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    return label


def load_picture(item, width: int, height: int) -> QPixmap | None:
    """A screenshot scaled to fit, or None when there is no readable image."""
    if item.source_type != "screenshot" or is_web(item.original_reference):
        return None
    reader = QImageReader(item.original_reference)
    reader.setAutoTransform(True)  # photos of screens carry a rotation flag
    size = reader.size()
    if size.isValid() and (size.width() > width or size.height() > height):
        # Scale while decoding, so a very tall page capture stays cheap.
        side = max(width, height) if reader.transformation().value & 4 else None
        box = QSize(side, side) if side else QSize(width, height)
        reader.setScaledSize(size.scaled(box, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return None
    if image.width() > width or image.height() > height:
        image = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return QPixmap.fromImage(image)


class SearchWindow(QWidget):
    _finished = Signal(object, object)  # (callback, future), from worker threads

    def __init__(self, recorder=None, transcriber=None, opener: Callable[[str], object] = webbrowser.open,
                 runner: Callable | None = None) -> None:
        super().__init__()
        self.library = None  # set once the search model has loaded
        self.recorder = recorder or Recorder()
        self.transcriber = transcriber or Transcriber()
        self.open_url = opener
        self.on_settings: Callable[[], None] = lambda: None
        self.hide_on_blur = True
        self.results: list = []
        self._keywords: list[str] = []
        self._related: list = []
        self._answer = None
        self._source = None
        self._last_query = ""
        self._search_seq = 0
        self._answer_seq = 0
        self._search_seq_at_ask = 0
        self._voice_seq = 0
        self._transcribing = False
        self._pool = None if runner else ThreadPoolExecutor(max_workers=2)
        self.run = runner or self._run_in_background
        self._finished.connect(lambda callback, future: callback(future))

        self.setWindowTitle("FindThat")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(STYLE)
        self.resize(780, 520)
        self._build()

        self._typing = QTimer(self, singleShot=True, interval=150)
        self._typing.timeout.connect(self.search_now)
        self._listening = QTimer(self, interval=100)
        self._listening.timeout.connect(self._check_listening)

    # --- layout ----------------------------------------------------------
    def _build(self) -> None:
        card = QWidget(objectName="card")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        layout = QVBoxLayout(card)

        top = QHBoxLayout()
        self.input = QLineEdit(placeholderText="What are you trying to remember?")
        self.input.textEdited.connect(self._edited)
        self.input.installEventFilter(self)
        self.mic = QPushButton("🎤 Speak", objectName="mic", toolTip="Speak (Ctrl+M)")
        self.mic.clicked.connect(self.toggle_voice)
        settings = QPushButton("Settings", toolTip="Settings (Ctrl+,)")
        settings.clicked.connect(lambda: self.on_settings())
        close = QPushButton("✕", objectName="close", toolTip="Hide (Esc)")
        close.clicked.connect(self.hide)
        for button in (self.mic, settings, close):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        top.addWidget(self.input, 1)
        top.addWidget(self.mic)
        top.addWidget(settings)
        top.addWidget(close)
        layout.addLayout(top)

        chips = QHBoxLayout()
        self.chips = QButtonGroup(self)
        for index, (name, source) in enumerate(SOURCES):
            chip = QPushButton(name, checkable=True, checked=source is None)
            chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            chip.clicked.connect(lambda _=False, s=source: self.set_source(s))
            self.chips.addButton(chip, index)
            chips.addWidget(chip)
        chips.addStretch()
        layout.addLayout(chips)

        self.status = _label("muted")
        layout.addWidget(self.status)
        self.answer = _link_label("answer", self._link)
        self.answer.hide()
        layout.addWidget(self.answer)

        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setIconSize(QSize(64, 44))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.currentRowChanged.connect(self._show_detail)
        self.list.itemDoubleClicked.connect(lambda _: self.open_result())
        body.addWidget(self.list, 5)

        detail = QWidget(objectName="detail")
        side = QVBoxLayout(detail)
        self.title, self.meta = _label("title"), _label("muted")
        self.link = _link_label("muted", self._link)  # the page or file, clickable
        self.snippet, self.why = _label(), _label("muted")
        self.related = _link_label("muted", self._link)
        self.picture = QLabel(alignment=Qt.AlignmentFlag.AlignHCenter)
        for widget in (self.title, self.link, self.meta, self.picture, self.snippet, self.why,
                       self.related):
            side.addWidget(widget)
        side.addStretch()
        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(detail)
        self.scroll.viewport().setStyleSheet("background: transparent;")
        right = QVBoxLayout()
        right.addWidget(self.scroll)
        buttons = QHBoxLayout()
        self.open_button = QPushButton("Open")
        self.open_button.clicked.connect(lambda: self.open_result())
        self.remove_button = QPushButton("Remove", toolTip="Remove from the index (the original stays)")
        self.remove_button.clicked.connect(self.remove_result)
        for button in (self.open_button, self.remove_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            buttons.addWidget(button)
        buttons.addStretch()
        right.addLayout(buttons)
        body.addLayout(right, 4)
        layout.addLayout(body, 1)

        hint = _label("muted")
        hint.setText("↑↓ choose · Enter open · Ctrl+M speak · Esc hide · "
                     "say “open the second one” or “only screenshots”")
        layout.addWidget(hint)

        QShortcut(QKeySequence("Ctrl+M"), self, activated=self.toggle_voice)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.on_settings())
        QShortcut(QKeySequence("Esc"), self, activated=self.escape)
        self._show_detail(-1)

    # --- background work -------------------------------------------------
    def _run_in_background(self, work: Callable, done: Callable[[Future], None]) -> None:
        self._pool.submit(work).add_done_callback(lambda f: self._finished.emit(done, f))

    # --- showing and hiding ----------------------------------------------
    def summon(self) -> None:
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.resize(min(780, area.width()), min(520, area.height()))
        self.move(area.center().x() - self.width() // 2, area.top() + area.height() // 6)
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()
        self.input.selectAll()  # typing replaces the last search

    def toggle(self) -> None:
        if self.isVisible() and self.isActiveWindow():
            self.hide()
        else:
            self.summon()

    def summon_and_listen(self) -> None:
        if not self.isVisible() or not self.isActiveWindow():
            self.summon()
        self.toggle_voice()

    def escape(self) -> None:
        if self.recorder.recording or self._transcribing:
            self.cancel_voice()
            self.status.setText("Voice cancelled.")
        else:
            self.hide()

    def mousePressEvent(self, event) -> None:
        # No title bar, so dragging any empty part of the window moves it.
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def hideEvent(self, event) -> None:
        self.cancel_voice()  # the microphone never stays on behind a hidden window
        super().hideEvent(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            QTimer.singleShot(100, self._hide_if_left)

    def _hide_if_left(self) -> None:
        busy = self.recorder.recording or self._transcribing
        if self.hide_on_blur and not busy and QApplication.activeWindow() is None:
            self.hide()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.results:
                step = 1 if key == Qt.Key.Key_Down else -1
                self.list.setCurrentRow((self.list.currentRow() + step) % len(self.results))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.submit()
                return True
        return super().eventFilter(obj, event)

    # --- searching -------------------------------------------------------
    def set_library(self, library) -> None:
        self.library = library
        total = sum(library.engine.counts().values())
        self.status.setText(f"{total} items in your memory." if total else
                            "Your memory is empty. Open Settings to add files or sample data.")
        if self.input.text().strip():
            self.search_now()

    def _edited(self, text: str) -> None:
        self._typing.stop()
        if could_become_command(text):
            if parse_command(text):
                self.status.setText("Press Enter to do this.")
            return
        self._typing.start()

    def submit(self) -> None:
        command = parse_command(self.input.text())
        if command:
            self.execute(command)
        elif self._typing.isActive() or could_become_command(self.input.text()):
            self.search_now()  # Enter before the results caught up
        else:
            self.open_result()

    def set_source(self, source: str | None) -> None:
        self._source = source
        self.chips.button([s for _, s in SOURCES].index(source)).setChecked(True)
        if parse_command(self.input.text()) is None:
            self.search_now()

    def search_now(self) -> None:
        self._typing.stop()
        self._search_seq += 1
        text = self.input.text().strip()
        if not text:
            self._show_results([])
            self.status.setText("")
            return
        self._last_query = text
        if self.library is None:
            self.status.setText("Still loading the search model…")
            return
        seq, engine, source = self._search_seq, self.library.engine, self._source

        def done(future: Future) -> None:
            if seq != self._search_seq:
                return  # a newer search has started
            if future.exception():
                self.status.setText(f"Search failed: {future.exception()}")
                return
            response = future.result()
            self._keywords = response.query.keywords
            results = response.results or response.hidden
            self._show_results(results)
            n = len(response.results)
            note = f"{n} match{'es' if n != 1 else ''} · {response.elapsed_ms:.0f} ms"
            if "date" in response.relaxed_filters:
                note += " · nothing from that time, showing the closest dates"
            if not n:
                note = ("Nothing matches well. The closest anyway:" if results else
                        "Nothing matches yet. Try other words you remember.")
            self.status.setText(note)
            if n and self.library.answer_consent and is_question(text):
                self.ask(text, response.results)

        self._show_answer(None)
        self.run(lambda: engine.search(text, source_filter=source), done)

    # --- answers (Gemini, only with consent) -----------------------------
    def ask(self, question: str, results: list) -> None:
        self._answer_seq += 1
        seq = self._answer_seq
        self.answer.setText("Writing an answer from your results…")
        self.answer.show()

        def done(future: Future) -> None:
            if seq != self._answer_seq or self._search_seq_at_ask != self._search_seq:
                return  # a newer search or answer has started
            if future.exception():
                self._show_answer(None)
                self.answer.setText(html.escape(f"No answer: {future.exception()}"))
                self.answer.show()
                return
            self._show_answer(future.result())

        self._search_seq_at_ask = self._search_seq
        self.run(lambda: answer_question(question, results, consent=True), done)

    def _show_answer(self, reply) -> None:
        self._answer = reply
        if reply is None:
            self.answer.hide()
            self.answer.clear()
            return
        text = html.escape(reply.text)
        for n in range(1, len(reply.sources) + 1):  # [2] opens source 2
            text = text.replace(f"[{n}]", f"<a href='src:{n}'>[{n}]</a>")
        cited = reply.cited  # "Not in your memory." cites nothing, so lists nothing
        names = " · ".join(f"<a href='src:{n}'>[{n}] {html.escape(_short(reply.sources[n - 1].item.title, 40))}</a>"
                           for n in cited)
        self.answer.setText(f"{text}<br><span style='color:#6F6E77'>{names}</span>" if names else text)
        self.answer.show()

    def _show_results(self, results: list) -> None:
        self.results = results
        self.list.clear()
        for hit in results:
            title = " ".join(hit.item.title.split())
            entry = QListWidgetItem(f"{title}\n{meta_line(hit.item)}")
            thumbnail = load_picture(hit.item, 64, 44)
            if thumbnail:
                entry.setIcon(QIcon(thumbnail))
            self.list.addItem(entry)
        self.list.setCurrentRow(0 if results else -1)
        self._show_detail(self.list.currentRow())

    def _show_detail(self, row: int) -> None:
        hit = self.results[row] if 0 <= row < len(self.results) else None
        item = hit.item if hit else None
        self.title.setText(item.title if item else "")
        self.meta.setText(f"{hit.strength} · {meta_line(item)}" if hit else "")
        self.snippet.setText(snippet(item, self._keywords, limit=600) if item else "")
        self.why.setText("Why: " + " · ".join(hit.reasons) if hit else "")
        self.link.setText(self._link_html(item) if item else "")
        width = max(200, self.scroll.viewport().width() - 36)
        picture = load_picture(hit.item, width, 260) if hit else None
        self.picture.setPixmap(picture or QPixmap())
        self.picture.setVisible(picture is not None)
        self._related = self.library.engine.related(item.id) if item and self.library else []
        self.related.setText("Related: " + " · ".join(
            f"<a href='rel:{n}'>{html.escape(_short(other.title, 40))}</a>"
            for n, other in enumerate(self._related)) if self._related else "")
        self.open_button.setVisible(hit is not None)
        self.remove_button.setVisible(hit is not None)

    @staticmethod
    def _link_html(item) -> str:
        ref = item.original_reference
        if is_web(ref):
            return f"<a href='open'>{html.escape(_short(ref, 70))}</a>"
        if ref:
            return f"<a href='open'>Open {html.escape(_short(ref.replace(chr(92), '/').rsplit('/', 1)[-1], 60))}</a>"
        return ""

    def _link(self, href: str) -> None:
        """A click on a link in the detail panel or the answer."""
        kind, _, number = href.partition(":")
        if kind == "open":
            self.open_result()
        elif kind == "rel" and number.isdigit() and int(number) < len(self._related):
            self._open_item(self._related[int(number)])
        elif kind == "src" and self._answer and number.isdigit() \
                and 1 <= int(number) <= len(self._answer.sources):
            self._open_item(self._answer.sources[int(number) - 1].item)

    # --- acting on results ------------------------------------------------
    def open_result(self, index: int | None = None) -> None:
        row = self.list.currentRow() if index is None else index
        if index == -1:
            row = len(self.results) - 1
        if not 0 <= row < len(self.results):
            self.status.setText("There is no such result to open.")
            return
        self._open_item(self.results[row].item)

    def _open_item(self, item) -> None:
        ref = item.original_reference
        # Only web addresses and existing files are opened, never other schemes.
        opened = bool(self.open_url(ref)) if is_web(ref) else open_original(ref)
        if opened:
            self.hide()
        else:
            self.status.setText("Couldn't open it: the original may no longer be there.")

    def remove_result(self) -> None:
        row = self.list.currentRow()
        if self.library and 0 <= row < len(self.results):
            self.library.engine.remove_with_related(self.results[row].item.id)
            self.search_now()

    def execute(self, command) -> None:
        if parse_command(self.input.text()):  # typed: put the search back in the box
            self.input.setText(self._last_query)
        if command.action == "open":
            self.open_result(command.value)
        elif command.action == "filter":
            self.set_source(command.value)
        elif command.action == "hide":
            self.hide()
        elif command.action == "settings":
            self.on_settings()
        elif command.action == "clear":
            self.input.clear()
            self._last_query = ""
            self.search_now()

    # --- voice -----------------------------------------------------------
    def toggle_voice(self) -> None:
        if self._transcribing:
            return
        if self.recorder.recording:
            self._finish_listening()
            return
        try:
            self.recorder.start()
        except VoiceError as exc:
            self.status.setText(str(exc))
            return
        self._set_mic(True)
        self.status.setText("Listening… speak, then pause. Esc cancels.")
        self._listening.start()

    def _check_listening(self) -> None:
        if self.recorder.finished.is_set():
            self._finish_listening()

    def _set_mic(self, listening: bool) -> None:
        self.mic.setText("■ Stop" if listening else "🎤 Speak")
        self.mic.setProperty("listening", listening)
        self.mic.style().polish(self.mic)

    def cancel_voice(self) -> None:
        self._listening.stop()
        self._voice_seq += 1
        self._transcribing = False
        if self.recorder.recording:
            self.recorder.stop()
        self._set_mic(False)

    def _finish_listening(self) -> None:
        self._listening.stop()
        audio = self.recorder.stop()
        self._set_mic(False)
        self._transcribing = True
        self._voice_seq += 1
        seq = self._voice_seq
        self.status.setText("Transcribing…" if self.transcriber.loaded else
                            "Loading the speech model (the first time downloads it)…")

        def done(future: Future) -> None:
            if seq != self._voice_seq:
                return  # cancelled
            self._transcribing = False
            if future.exception():
                self.status.setText(str(future.exception()))
            else:
                self.heard(future.result())

        self.run(lambda: self.transcriber.transcribe(audio), done)

    def heard(self, text: str) -> None:
        """Act on what was said: a command, or a new search."""
        if not text:
            self.status.setText("Didn't catch that. Press Ctrl+M and try again.")
            return
        command = parse_command(text)
        if command:
            self.status.setText(f"Heard: {text}")
            self.execute(command)
        else:
            self.input.setText(text.rstrip("."))
            self.search_now()
