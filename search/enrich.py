"""Background enrichment: cloud vision descriptions after local OCR.

A Gemini description takes seconds per screenshot; local OCR takes well under
one. With the user's consent the watcher indexes OCR text at once, then hands
the file here; a worker thread asks the vision model and replaces the entry
(same `shot_` id, so it is an update, not a second result).

    enricher = Enricher(index)                 # vision from GEMINI_API_KEY, if set
    watcher = Watcher(folders, on_index=index.upsert, on_remove=index.delete,
                      screenshot_consent=True, enrich=enricher.submit)
    enricher.start()

Vision replies are cached in SQLite by image hash, so an image is never sent
twice, even after it is moved, re-indexed or the index is cleared.
"""

from __future__ import annotations

import hashlib
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Callable

from storage.index import Index

log = logging.getLogger(__name__)

VisionAnalyzer = Callable[[bytes], dict]


class Enricher:
    def __init__(self, index: Index, vision: VisionAnalyzer | None = None, *,
                 wait_seconds: float = 30.0, poll_seconds: float = 0.2):
        if vision is None and os.environ.get("GEMINI_API_KEY"):
            from ingestion.screenshots import gemini_analyzer
            vision = gemini_analyzer(os.environ["GEMINI_API_KEY"])
        self.index = index
        self.vision = vision
        self.wait_seconds = wait_seconds    # how long to wait for the OCR entry to be stored
        self.poll_seconds = poll_seconds
        self.queue: queue.Queue[Path | None] = queue.Queue()
        self.enriched = 0
        self.cache_hits = 0
        self.errors: dict[str, str] = {}
        self._thread: threading.Thread | None = None

    @property
    def enabled(self) -> bool:
        return self.vision is not None

    def submit(self, path: str | Path) -> None:
        if self.enabled:
            self.queue.put(Path(path))

    def cached_vision(self, image: bytes) -> dict:
        """The vision model through the cache. Only successful replies are kept."""
        key = hashlib.sha256(image).hexdigest()
        hit = self.index.db.cached_vision(key)
        if hit is not None:
            self.cache_hits += 1
            return hit
        reply = self.vision(image)
        if isinstance(reply, dict) and (reply.get("text") or reply.get("summary")):
            self.index.db.cache_vision(key, reply)
        return reply

    def process(self, path: Path) -> bool:
        """Enrich one screenshot now. True if its entry was replaced."""
        from ingestion.screenshots import process_screenshots

        try:
            data = path.read_bytes()
        except OSError as exc:  # deleted or moved since it was queued
            self.errors[str(path)] = f"{type(exc).__name__}: {exc}"
            return False
        item_id = "shot_" + hashlib.sha256(data).hexdigest()[:16]
        # Write after the OCR entry, never before it, or the OCR entry would win.
        deadline = time.monotonic() + self.wait_seconds
        while self.index.get(item_id) is None:
            if time.monotonic() > deadline:
                self.errors[str(path)] = "OCR entry never stored; skipped"
                return False
            time.sleep(self.poll_seconds)
        result = process_screenshots([path], consent=True, vision=self.cached_vision)
        if result.errors or not result.items:
            self.errors[str(path)] = "; ".join(result.errors.values()) or "no item"
            return False
        if result.warnings:  # vision failed and it fell back to OCR: nothing new
            self.errors[str(path)] = "; ".join(result.warnings.values())
            return False
        self.index.upsert(result.items)
        self.enriched += 1
        return True

    def _run(self) -> None:
        while True:
            path = self.queue.get()
            try:
                if path is None:
                    return
                self.process(path)
            except Exception:  # never let one file stop the worker
                log.exception("Enriching %s failed", path)
            finally:
                self.queue.task_done()

    def start(self) -> threading.Thread:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="findthat-enrich", daemon=True)
            self._thread.start()
        return self._thread

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            self.queue.put(None)
            self._thread.join(timeout=5)

    def drain(self) -> None:
        """Block until everything queued so far is done (tests, CLI)."""
        self.queue.join()
