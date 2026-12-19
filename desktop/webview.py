"""The record-shelf search window: the page in desktop/web/ drawn by Qt's web view.

Searching, voice, spoken commands and opening stay SearchWindow's own code. This
class only replaces its widgets with the page and passes what happens across a
QWebChannel. Design and states: DESIGN.md.

The page is served from the app's own findthat:// scheme, from a private,
off-the-record browser profile: it never navigates, never loads anything from
the network or the disk except its three files and the pictures of the current
results, and stores nothing.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import shiboken6
from PySide6.QtCore import (
    QBuffer, QCoreApplication, QFile, QIODevice, QObject, Qt, QUrl, QUrlQuery, Signal, Slot,
)

SCHEME = b"findthat"
PAGE_URL = "findthat://app/index.html"
WEB_DIR = Path(__file__).resolve().parent / "web"
FILES = {"index.html": b"text/html", "app.css": b"text/css", "app.js": b"text/javascript",
         "fonts/manrope.woff2": b"font/woff2", "fonts/jetbrains-mono.woff2": b"font/woff2"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".tif", ".tiff"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac", ".opus"}
CHANNEL_JS = ":/qtwebchannel/qwebchannel.js"  # ships inside Qt
ERRORS = ("Search failed", "Couldn't", "Didn't catch", "No microphone", "There is no such")

if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")  # Chromium refuses to sandbox as root

# Importing these before the QApplication exists is what Qt's web view needs.
from PySide6.QtWebChannel import QWebChannel  # noqa: E402
from PySide6.QtWebEngineCore import (  # noqa: E402
    QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestJob,
    QWebEngineUrlScheme, QWebEngineUrlSchemeHandler,
)
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QLineEdit, QVBoxLayout  # noqa: E402

from app_support import is_web, preview  # noqa: E402
from desktop.commands import parse_command  # noqa: E402
from desktop.window import SearchWindow, load_picture  # noqa: E402
from search.ranking import humanize_age  # noqa: E402
from storage.models import SOURCE_LABELS  # noqa: E402

_registered = False


def register_scheme() -> bool:
    """Make findthat:// known to the web view. Possible only before the
    QApplication is created; False when that moment has passed."""
    global _registered
    if not _registered and QCoreApplication.instance() is None:
        scheme = QWebEngineUrlScheme(SCHEME)
        scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
        scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme)
        QWebEngineUrlScheme.registerScheme(scheme)
        _registered = True
    return _registered


register_scheme()


def short_folder(path: Path) -> str:
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


def kind_of(item, path: Path | None, web: bool) -> str:
    """What the memory is, so the page can draw it as that thing: a record for
    a web page, a photo for a picture, a CD for music, paper for a document."""
    if web:
        return "web"
    ext = path.suffix.lower() if path else ""
    if item.source_type == "screenshot" or ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    return "doc" if item.source_type == "file" else "text"


def result_for_page(hit, now: datetime | None = None) -> dict:
    """What the page shows for one result. Only text; the page inserts it as text."""
    item = hit.item
    ref = item.original_reference or ""
    web = is_web(ref)
    path = None if web or not ref else Path(ref)
    try:
        age = humanize_age(item.dt, now or datetime.now())
    except ValueError:
        age = ""
    return {
        "id": item.id,
        "title": " ".join(item.title.split()) or "Untitled",
        "source": item.source_type,
        "kind": kind_of(item, path, web),
        "label": SOURCE_LABELS.get(item.source_type, item.source_type),
        "age": age,
        "strength": hit.strength,
        "score": round(float(hit.score), 4),
        "reasons": list(hit.reasons),
        "text": preview(item, limit=420),
        "web": web,
        "site": (urlparse(ref).hostname or "") if web else "",
        "folder": short_folder(path.parent) if path else "",
        "location": item.location,
        "where": item.location,
        "ext": path.suffix[1:].upper()[:5] if path else "",
        "picture": item.source_type == "screenshot" and path is not None and path.is_file(),
    }


class Bridge(QObject):
    """The page's way into the app (slots) and the app's way into the page (signals)."""

    results = Signal(str)
    selected = Signal(int)
    status = Signal(str)
    listening = Signal(str)  # off, on or busy (writing down what was said)
    query = Signal(str)
    source = Signal(str)
    info = Signal(str)
    summoned = Signal()
    hidden = Signal()

    def __init__(self, window: WebSearchWindow) -> None:
        super().__init__()
        self.window = window

    @Slot()
    def ready(self) -> None:
        self.window.page_ready()

    @Slot(str)
    def typed(self, text: str) -> None:
        self.window.input.setText(text)
        self.window._edited(text)

    @Slot(str)
    def key(self, name: str) -> None:
        window, n = self.window, len(self.window.results)
        if name in ("down", "up") and n:
            step = 1 if name == "down" else -1
            window.list.setCurrentRow((window.list.currentRow() + step) % n)
        elif name == "enter":
            window.submit()

    @Slot(int)
    def choose(self, index: int) -> None:
        if 0 <= index < len(self.window.results):
            self.window.list.setCurrentRow(index)

    @Slot(int)
    def open(self, index: int) -> None:
        if 0 <= index < len(self.window.results):
            self.window.open_result(index)

    @Slot(int)
    def remove(self, index: int) -> None:
        if 0 <= index < len(self.window.results):
            self.window.list.setCurrentRow(index)
            self.window.remove_result()

    @Slot(str)
    def setSource(self, source: str) -> None:  # noqa: N802 (the page's name)
        if source in ("", "screenshot", "file", "history", "bookmark"):
            self.window.set_source(source or None)

    @Slot()
    def voice(self) -> None:
        self.window.toggle_voice()

    @Slot()
    def escape(self) -> None:
        self.window.escape()

    @Slot()
    def settings(self) -> None:
        self.window.on_settings()

    @Slot()
    def hide(self) -> None:
        self.window.hide()

    @Slot()
    def drag(self) -> None:
        if self.window.windowHandle():
            self.window.windowHandle().startSystemMove()


class _Status:
    """Stands in for SearchWindow's status label."""

    def __init__(self, window: WebSearchWindow) -> None:
        self.window, self._text = window, ""

    def setText(self, text: str) -> None:  # noqa: N802 (QLabel's name)
        self._text = text
        self.window.send_status()

    def text(self) -> str:
        return self._text


class _Selection:
    """Stands in for SearchWindow's result list: which result is pulled out."""

    def __init__(self, window: WebSearchWindow) -> None:
        self.window, self.row = window, -1

    def currentRow(self) -> int:  # noqa: N802 (QListWidget's name)
        return self.row

    def setCurrentRow(self, row: int) -> None:  # noqa: N802
        self.row = row
        self.window._show_detail(row)


class _Files(QWebEngineUrlSchemeHandler):
    """Serves findthat://app/: the page's files, and pictures of current results."""

    def __init__(self, window: WebSearchWindow) -> None:
        super().__init__(window)
        self.window = window

    def requestStarted(self, job: QWebEngineUrlRequestJob) -> None:  # noqa: N802
        url = job.requestUrl()
        name = url.path().lstrip("/")
        data, mime = None, b""
        if job.requestMethod() == b"GET" and url.host() == "app":
            if name in FILES:
                data, mime = (WEB_DIR / name).read_bytes(), FILES[name]
            elif name == "qwebchannel.js":
                resource = QFile(CHANNEL_JS)
                if resource.open(QIODevice.OpenModeFlag.ReadOnly):
                    data, mime = bytes(resource.readAll()), b"text/javascript"
            elif name.startswith("picture/"):
                query = QUrlQuery(url)
                data = self.window.picture_bytes(name[len("picture/"):], _size(query.queryItemValue("w")),
                                                 _size(query.queryItemValue("h")))
                mime = b"image/jpeg"
        if data is None:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        buffer = QBuffer(job)
        buffer.setData(data)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(mime, buffer)


def _size(value: str) -> int:
    try:
        return max(64, min(1024, int(value)))
    except ValueError:
        return 420


class _Page(QWebEnginePage):
    """Shows only the app's own page: every other navigation is refused, so a
    link in a title can never take the window anywhere."""

    def acceptNavigationRequest(self, url, kind, is_main_frame) -> bool:  # noqa: N802
        return url.toString() == PAGE_URL

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:  # noqa: N802
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            print(f"page: {message} ({source}:{line})", file=sys.stderr)


class WebSearchWindow(SearchWindow):
    WINDOW_SIZE = (1440, 804)  # the room's shape; smaller screens get it scaled down

    def _build(self) -> None:
        self.bridge = Bridge(self)
        self.status = _Status(self)
        self.list = _Selection(self)
        self.input = QLineEdit()  # never shown: the page's box is the real one
        self.input.textChanged.connect(self.bridge.query.emit)
        self._ready = False
        self._loaded = False
        self._pictures: dict[tuple[str, int, int], bytes] = {}

        # Qt's default profile is off the record (nothing is written to disk) and
        # lives as long as the app, so it always outlasts the page as Qt needs.
        self.profile = QWebEngineProfile.defaultProfile()
        if not self.profile.isOffTheRecord():  # older Qt: a nameless profile is
            self.profile = QWebEngineProfile(QCoreApplication.instance())
        self.profile.removeUrlScheme(SCHEME)  # an earlier window's handler
        self.profile.installUrlSchemeHandler(SCHEME, _Files(self))
        self.page = _Page(self.profile, self)
        self.page.setBackgroundColor(Qt.GlobalColor.transparent)
        settings = self.page.settings()
        for attribute, on in ((QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False),
                              (QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False),
                              (QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False),
                              (QWebEngineSettings.WebAttribute.PluginsEnabled, False)):
            settings.setAttribute(attribute, on)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        self.page.setWebChannel(self.channel)

        self.view = QWebEngineView(self)
        self.view.setPage(self.page)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        self.view.load(QUrl(PAGE_URL))
        QCoreApplication.instance().aboutToQuit.connect(self.dispose)

    def dispose(self) -> None:
        """Delete the page now. Qt needs every page gone before the profile it
        uses, and the profile goes when the app does."""
        if getattr(self, "page", None) is not None:
            page, self.page = self.page, None
            shiboken6.delete(self.view)
            shiboken6.delete(page)

    # --- the page ----------------------------------------------------------
    def page_ready(self) -> None:
        """The page has loaded (again): send it everything it should show."""
        self._ready = True
        self.send_info()
        self.bridge.source.emit(self._source or "")
        self.bridge.query.emit(self.input.text())
        self._send_voice()
        self._send_results()
        self.send_status()
        if self.isVisible():
            self.bridge.summoned.emit()

    def send_info(self) -> None:
        total = sum(self.library.engine.counts().values()) if self.library else 0
        self.bridge.info.emit(json.dumps({"loaded": self.library is not None, "total": total}))

    def send_status(self) -> None:
        text = self.status.text()
        kind = "error" if text.startswith(ERRORS) else ""
        self.bridge.status.emit(json.dumps({"text": text, "kind": kind}))

    def _send_results(self) -> None:
        now = datetime.now()
        self.bridge.results.emit(json.dumps([result_for_page(hit, now) for hit in self.results]))
        if 0 <= self.list.row < len(self.results):
            self.bridge.selected.emit(self.list.row)

    def _send_voice(self) -> None:
        busy = self.__dict__.get("_busy", False)
        self.bridge.listening.emit("busy" if busy else "on" if self.recorder.recording else "off")

    def picture_bytes(self, item_id: str, width: int, height: int) -> bytes | None:
        """A JPEG of a current result's screenshot; None for anything else."""
        key = (item_id, width, height)
        if key not in self._pictures:
            hit = next((h for h in self.results if h.item.id == item_id), None)
            pixmap = load_picture(hit.item, width, height) if hit else None
            if pixmap is None:
                return None
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            pixmap.save(buffer, "JPEG", 88)
            self._pictures[key] = bytes(buffer.data())
        return self._pictures[key]

    # --- SearchWindow's drawing, done by the page ---------------------------
    @property
    def _transcribing(self) -> bool:
        return self.__dict__.get("_busy", False)

    @_transcribing.setter
    def _transcribing(self, value: bool) -> None:
        self.__dict__["_busy"] = value
        if self.__dict__.get("_ready"):
            self._send_voice()

    def _set_mic(self, listening: bool) -> None:
        if self._ready:
            self._send_voice()

    def set_library(self, library) -> None:
        super().set_library(library)
        self.send_info()

    def set_source(self, source: str | None) -> None:
        self._source = source
        self.bridge.source.emit(source or "")
        if parse_command(self.input.text()) is None:
            self.search_now()

    def _show_results(self, results: list) -> None:
        self.results = results
        self._pictures.clear()
        self.list.row = 0 if results else -1
        self._send_results()

    def _show_detail(self, row: int) -> None:
        if 0 <= row < len(self.results):
            self.bridge.selected.emit(row)

    def remove_result(self) -> None:
        super().remove_result()
        self.send_info()

    def summon(self) -> None:
        if self.page is None:
            return  # quitting
        super().summon()
        self.view.setFocus()
        self.bridge.summoned.emit()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self.bridge.hidden.emit()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pass  # the page asks to be dragged (Bridge.drag)
