"""The index plus the things the desktop app remembers between runs:
watched folders, whether watching is on, and screenshot consent."""

from __future__ import annotations

from pathlib import Path

from app_support import DATA_DIR
from ingestion.watcher import Watcher, suggested_folders
from search.enrich import Enricher
from search.retrieval import SearchEngine


class Library:
    def __init__(self, engine: SearchEngine, data_dir: Path = DATA_DIR) -> None:
        self.engine = engine
        self.state_path = Path(data_dir) / "watch_state.json"
        self._stop = None
        self._thread = None
        self._enricher: Enricher | None = None
        self.last_change = ""

    @property
    def consent(self) -> bool:
        """Whether screenshots may be sent to Gemini. Off unless the user ticks it."""
        return self.engine.db.get_setting("screenshot_consent", False) is True

    @consent.setter
    def consent(self, value: bool) -> None:
        self.engine.db.set_setting("screenshot_consent", bool(value))
        if self.watching:  # the running watcher was built with the old answer
            self.start_watching(self.folders)

    @property
    def answer_consent(self) -> bool:
        """Whether questions may be answered by Gemini from the top results. Off by default."""
        return self.engine.db.get_setting("answer_consent", False) is True

    @answer_consent.setter
    def answer_consent(self, value: bool) -> None:
        self.engine.db.set_setting("answer_consent", bool(value))

    @property
    def folders(self) -> list[str]:
        saved = self.engine.db.get_setting("watch_folders", None)
        return saved if saved is not None else [str(p) for p in suggested_folders()]

    @property
    def watching(self) -> bool:
        return self._stop is not None

    def start_watching(self, folders: list[str]) -> bool:
        """Watch the folders that exist; False when none of them do."""
        good = [f.strip() for f in folders if f.strip() and Path(f.strip()).expanduser().is_dir()]
        if not good:
            return False
        self._halt()
        consent = self.consent
        if consent and self._enricher is None:
            # Screenshots are searchable from local OCR at once; Gemini's
            # description is added in the background.
            self._enricher = Enricher(self.engine)
            self._enricher.start()
        watcher = Watcher(good, on_index=self.engine.index, on_remove=self.engine.remove,
                          state_path=self.state_path, screenshot_consent=consent,
                          enrich=self._enricher.submit if consent else None)

        def remember(report):
            if report.changed:
                self.last_change = report.summary()

        self._thread, self._stop = watcher.start(interval=10, on_report=remember)
        self.engine.db.set_setting("watch_folders", good)
        self.engine.db.set_setting("watching", True)
        return True

    def stop_watching(self) -> None:
        self._halt()
        self.engine.db.set_setting("watching", False)

    def resume(self) -> None:
        if self.engine.db.get_setting("watching", False):
            self.start_watching(self.folders)

    def _halt(self) -> None:
        if self._stop:
            self._stop.set()
            self._thread.join(5)
            self._stop = self._thread = None

    def delete_everything(self) -> None:
        """Empty the index and stop watching, so nothing comes straight back."""
        self.stop_watching()
        self.engine.clear()
        self.state_path.unlink(missing_ok=True)

    def close(self) -> None:
        self._halt()  # "watching" stays on, so it resumes at the next start
        if self._enricher:
            self._enricher.stop()
