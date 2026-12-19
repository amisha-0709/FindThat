"""Start the desktop app:  python -m desktop   (or desktop.bat / desktop.command)

It waits in the system tray. Ctrl+Shift+Space shows or hides the search bar and
Ctrl+Alt+F opens it listening. Set FINDTHAT_HOTKEY / FINDTHAT_VOICE_HOTKEY
to change them. Starting it a second time shows the running one.
"""

from __future__ import annotations

import faulthandler
import getpass
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _setup_process() -> None:
    os.chdir(ROOT)  # the index is ./data, shared with the web page
    if sys.stdout is None or sys.stderr is None:  # pythonw has no console
        Path("data").mkdir(exist_ok=True)
        log = open("data/desktop.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = log
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")  # Gemini keys, used only with consent
    except ImportError:
        pass


def main(argv: list[str] | None = None) -> int:
    _setup_process()

    from PySide6.QtCore import QObject, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    from desktop.hotkey import GlobalHotkeys

    # The record-shelf window needs Qt's web view, which must be set up before
    # the QApplication exists. Without it, or with FINDTHAT_CLASSIC_UI=1, the
    # plain search bar is used.
    webview = None
    if os.getenv("FINDTHAT_CLASSIC_UI", "") not in ("1", "true", "yes"):
        try:
            from desktop import webview
        except ImportError as exc:
            print(f"Using the plain search bar: Qt's web view is not available ({exc}).", file=sys.stderr)

    app = QApplication(sys.argv[:1] + (argv or []))
    app.setApplicationName("FindThat")
    app.setQuitOnLastWindowClosed(False)

    # One instance per user and install: a second start shows the first.
    name = "findthat-" + hashlib.sha256(f"{getpass.getuser()}|{ROOT}".encode()).hexdigest()[:12]
    probe = QLocalSocket()
    probe.connectToServer(name)
    if probe.waitForConnected(500):
        probe.write(b"show")
        probe.waitForBytesWritten(500)
        return 0

    from desktop.library import Library
    from desktop.settings import SettingsDialog
    from desktop.window import SearchWindow
    from search.retrieval import SearchEngine

    window = webview.WebSearchWindow() if webview else SearchWindow()

    class Signals(QObject):  # hotkeys fire on their own thread
        toggle = Signal()
        listen = Signal()

    signals = Signals()
    signals.toggle.connect(window.toggle, Qt.ConnectionType.QueuedConnection)
    signals.listen.connect(window.summon_and_listen, Qt.ConnectionType.QueuedConnection)

    QLocalServer.removeServer(name)
    server = QLocalServer()
    server.listen(name)

    def another_start() -> None:
        connection = server.nextPendingConnection()
        connection.disconnected.connect(connection.deleteLater)
        window.summon()

    server.newConnection.connect(another_start)

    def open_settings() -> None:
        if window.library is None:
            window.status.setText("Still loading the search model…")
            return
        if not window.hide_on_blur:
            return  # settings is already open
        window.hide_on_blur = False
        SettingsDialog(window.library, window.run, window if window.isVisible() else None).exec()
        window.hide_on_blur = True
        if window.isVisible():
            window.activateWindow()
            window.search_now()

    window.on_settings = open_settings

    summon_key = os.getenv("FINDTHAT_HOTKEY", "ctrl+shift+space")
    voice_key = os.getenv("FINDTHAT_VOICE_HOTKEY", "ctrl+alt+f")
    hotkeys = GlobalHotkeys({summon_key: signals.toggle.emit, voice_key: signals.listen.emit})

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#6E56CF"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 16, 16)
    painter.setPen(QColor("white"))
    painter.setFont(QFont("Sans Serif", 30, QFont.Weight.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "F")
    painter.end()

    tray = QSystemTrayIcon(QIcon(pixmap))
    menu = QMenu()
    menu.addAction(f"Search ({summon_key})", window.summon)
    menu.addAction(f"Voice search ({voice_key})", window.summon_and_listen)
    menu.addAction("Settings", open_settings)
    menu.addSeparator()
    menu.addAction("Quit FindThat", app.quit)
    tray.setContextMenu(menu)
    tray.setToolTip("FindThat")
    tray.activated.connect(lambda reason: window.summon()
                           if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()

    hotkeys.start()
    if hotkeys.failed:
        tray.showMessage("FindThat", f"Another app already uses {', '.join(hotkeys.failed)}. "
                         "Use the tray icon, or set FINDTHAT_HOTKEY in .env.")

    def loaded(future) -> None:
        if future.exception():
            window.status.setText(f"Couldn't open your index: {future.exception()}")
            window.summon()
            return
        window.set_library(future.result())

    def load_library() -> Library:
        library = Library(SearchEngine("data"))
        library.resume()
        return library

    window.run(load_library, loaded)
    window.status.setText("Loading the search model…")
    window.summon()

    def shut_down() -> None:
        hotkeys.stop()
        window.cancel_voice()
        if window.library:
            window.library.close()

    app.aboutToQuit.connect(shut_down)

    # If the interface stops responding for 15 s, write where every thread is
    # stuck to the console or data/desktop.log.
    def still_alive() -> None:
        faulthandler.dump_traceback_later(15, file=sys.stderr)

    heartbeat = QTimer(interval=5000)
    heartbeat.timeout.connect(still_alive)
    heartbeat.start()
    still_alive()
    try:
        return app.exec()
    finally:
        faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
