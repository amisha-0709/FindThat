"""Continuous background indexing (spec roadmap: "Automatically index new
files, screenshots and browsing activity").

The watcher looks at folders the user chose, finds files that are new, changed
or deleted since its last look, and hands the resulting items to the storage
layer through two callbacks:

    from ingestion.watcher import Watcher

    watcher = Watcher(
        ["~/Documents", "~/Downloads"],
        on_index=lambda items: store.upsert(items),     # list[Item]
        on_remove=lambda ids: store.delete(ids),        # list[str]
    )
    watcher.scan()                     # one pass, returns a ScanReport
    thread, stop = watcher.start()     # or keep watching in the background
    ...
    stop.set()

What it indexes, by file type:

* Documents (PDF, DOCX, TXT, Markdown): `ingestion.documents`.
* Chrome exports (`findthat-export*.json`, the files the FindThat extension
  saves to Downloads): `ingestion.chrome_import.parse_chrome_file`. This is how
  new browsing activity reaches the index without a manual import.
* Screenshots (PNG, JPG, WEBP, ...): `ingestion.screenshots.process_screenshots`
  once that module is in the checkout. Until then images are skipped, not
  failed. Screenshots are read with local OCR unless the user opted in with
  `screenshot_consent=True`; only then may they go to the cloud vision model.
  With an `enrich` callback (search/enrich.py), consented screenshots are
  indexed with local OCR first, so they are searchable in about a second, and
  the slower cloud description replaces that entry in the background.

Any other handler can be added with `watcher.add_handler(...)`.

Privacy: only the folders passed in are read; hidden files and folders,
`.env` files and anything matching `exclude` are never opened; nothing is sent
anywhere. The list of files already seen is kept in data/watch_state.json
(git-ignored) so a restart doesn't index everything again.

It polls (default every 10 seconds) instead of using OS file events: no extra
dependency, same behaviour on Windows, macOS and Linux, and it catches up on
files added while FindThat wasn't running.

Run it from the command line to see what it would index:

    python -m ingestion.watcher ~/Documents ~/Downloads --once
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from storage.models import Item

DEFAULT_STATE = Path("data") / "watch_state.json"
DEFAULT_EXCLUDE = (
    ".*",              # hidden files and folders (.ssh, .git, .env ...)
    "*.env",
    "node_modules",
    "__pycache__",
    "venv",
    "*.tmp",
    "*.crdownload",    # Chrome download still in progress
    "*.part",
    "~$*",             # Office lock files
)
DOCUMENT_EXTS = {".pdf", ".docx", ".txt", ".md"}
CHROME_EXPORT_GLOB = "findthat-export*.json"


class Ingested(list):
    """A handler's items, plus a note when it indexed with a fallback
    (e.g. a screenshot read by local OCR because the vision call failed)."""

    def __init__(self, items=(), warning: str = "",
                 after_index: Callable[[], None] | None = None):
        super().__init__(items)
        self.warning = warning
        # Run once the items are stored (e.g. queue a slower enrichment pass,
        # which must never be overtaken by this entry).
        self.after_index = after_index


@dataclass
class Handler:
    """Turns one file into items. `matches` decides which files it takes."""
    name: str
    matches: Callable[[Path], bool]
    ingest: Callable[[Path], list[Item]]
    # Chrome exports are snapshots: deleting the file from Downloads shouldn't
    # wipe the history it imported. Documents and screenshots are the reverse.
    remove_on_delete: bool = True


@dataclass
class ScanReport:
    indexed: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)    # not indexed
    warnings: dict[str, str] = field(default_factory=dict)  # indexed, with a fallback
    items: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.indexed or self.updated or self.removed)

    def summary(self) -> str:
        parts = [f"{len(self.indexed)} new", f"{len(self.updated)} updated",
                 f"{len(self.removed)} removed", f"{self.items} items"]
        if self.errors:
            parts.append(f"{len(self.errors)} skipped")
        if self.warnings:
            parts.append(f"{len(self.warnings)} with warnings")
        return ", ".join(parts)


def suggested_folders() -> list[Path]:
    """Folders worth offering the user to watch, if they exist on this machine.

    Nothing is watched until the user picks folders (spec: explicit permission).
    """
    home = Path.home()
    candidates = [
        home / "Desktop",               # macOS screenshots land here by default
        home / "Downloads",             # Chrome extension exports, downloaded PDFs
        home / "Documents",
        home / "Pictures" / "Screenshots",  # Windows (Win+PrtScn) and many Linux desktops
        home / "OneDrive" / "Pictures" / "Screenshots",
    ]
    return [p for p in candidates if p.is_dir()]


def _ingest_document(path: Path) -> list[Item]:
    from ingestion.documents import ingest_document
    return ingest_document(path)


def _ingest_chrome_export(path: Path) -> list[Item]:
    from ingestion.chrome_import import parse_chrome_file
    return parse_chrome_file(path.read_bytes())


def _screenshot_ingester(consent: bool,
                         enrich: Callable[[Path], None] | None = None) -> Callable[[Path], list[Item]]:
    two_pass = consent is True and enrich is not None

    def ingest(path: Path) -> list[Item]:
        from ingestion.screenshots import process_screenshots
        # Two passes: local OCR now, cloud vision later through `enrich`.
        result = process_screenshots([path], consent=consent and not two_pass)
        if result.errors and not result.items:
            raise ValueError("; ".join(result.errors.values()))
        after = (lambda: enrich(path)) if two_pass and result.items else None
        return Ingested(result.items, "; ".join(result.warnings.values()), after_index=after)
    return ingest


def _screenshot_suffixes() -> set[str]:
    from ingestion.screenshots import SUPPORTED_SUFFIXES
    return set(SUPPORTED_SUFFIXES)


def _module_available(name: str, attr: str) -> bool:
    try:
        module = __import__(name, fromlist=[attr])
    except ImportError:
        return False
    return hasattr(module, attr)


def default_handlers(screenshot_consent: bool = False,
                     enrich: Callable[[Path], None] | None = None) -> list[Handler]:
    """Handlers for every ingestion module present in this checkout.

    The screenshot module is built in its own pull request, so its handler is
    only added when the module is there. `screenshot_consent` is the user's
    opt-in to sending screenshots to the cloud vision model (spec, privacy).
    `enrich` (e.g. `Enricher.submit`) moves that cloud call off the indexing path.
    """
    handlers: list[Handler] = []
    if _module_available("ingestion.chrome_import", "parse_chrome_file"):
        handlers.append(Handler(
            "chrome export",
            lambda p: fnmatch.fnmatch(p.name.lower(), CHROME_EXPORT_GLOB),
            _ingest_chrome_export,
            remove_on_delete=False,
        ))
    handlers.append(Handler("document", lambda p: p.suffix.lower() in DOCUMENT_EXTS, _ingest_document))
    if _module_available("ingestion.screenshots", "process_screenshots"):
        suffixes = _screenshot_suffixes()
        handlers.append(Handler("screenshot", lambda p: p.suffix.lower() in suffixes,
                                _screenshot_ingester(screenshot_consent, enrich)))
    return handlers


class Watcher:
    def __init__(
        self,
        folders: Iterable[str | Path],
        on_index: Callable[[list[Item]], None],
        on_remove: Callable[[list[str]], None] | None = None,
        *,
        state_path: str | Path | None = DEFAULT_STATE,
        exclude: Iterable[str] = (),
        handlers: list[Handler] | None = None,
        settle_seconds: float = 2.0,
        max_file_mb: float = 50,
        screenshot_consent: bool = False,
        enrich: Callable[[Path], None] | None = None,
    ) -> None:
        self.folders = [Path(f).expanduser().resolve() for f in folders]
        self.on_index = on_index
        self.on_remove = on_remove or (lambda ids: None)
        self.state_path = Path(state_path) if state_path else None
        self.exclude = tuple(DEFAULT_EXCLUDE) + tuple(exclude)
        self.handlers = handlers if handlers is not None else default_handlers(screenshot_consent, enrich)
        # Files modified more recently than this are probably still being
        # written (a download, a save in progress); they are picked up next pass.
        self.settle_seconds = settle_seconds
        self.max_file_bytes = int(max_file_mb * 1024 * 1024)
        self._lock = threading.Lock()
        # path -> {"sig": [mtime_ns, size], "ids": [...], "handler": name}
        self.seen: dict[str, dict] = self._load_state()

    # -- configuration -------------------------------------------------------

    def add_handler(self, handler: Handler, first: bool = False) -> None:
        if first:
            self.handlers.insert(0, handler)
        else:
            self.handlers.append(handler)

    def handler_for(self, path: Path) -> Handler | None:
        return next((h for h in self.handlers if h.matches(path)), None)

    def is_excluded(self, path: Path, root: Path) -> bool:
        rel = path.relative_to(root)
        for part in rel.parts:
            if any(fnmatch.fnmatch(part, pattern) for pattern in self.exclude):
                return True
        return any(fnmatch.fnmatch(str(rel), pattern) for pattern in self.exclude)

    # -- state ---------------------------------------------------------------

    def _load_state(self) -> dict[str, dict]:
        if not self.state_path or not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}  # a corrupt state file only costs one full re-scan
        return data.get("files", {}) if isinstance(data, dict) else {}

    def _save_state(self) -> None:
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "files": self.seen}, indent=1), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def forget(self, path: str | Path) -> None:
        """Drop a file from the index and stop tracking it until it changes."""
        key = str(Path(path).expanduser().resolve())
        with self._lock:
            entry = self.seen.get(key)
            if not entry:
                return
            # Keep the file's signature so the next scan doesn't index it again;
            # with no ids left, it comes back only once the file changes.
            ids, entry["ids"] = entry.get("ids", []), []
            self._remove(ids)
            self._save_state()

    def _remove(self, ids: Iterable[str]) -> None:
        """Remove ids from the index unless another tracked file still owns them
        (identical screenshots in two folders share one content-based id)."""
        owned = {i for entry in self.seen.values() for i in entry.get("ids", [])}
        orphans = sorted(set(ids) - owned)
        if orphans:
            self.on_remove(orphans)

    # -- scanning ------------------------------------------------------------

    def _walk(self) -> Iterable[tuple[Path, Handler]]:
        for root in self.folders:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                here = Path(dirpath)
                dirnames[:] = sorted(d for d in dirnames if not self.is_excluded(here / d, root))
                for name in sorted(filenames):
                    path = here / name
                    if path.is_symlink() or self.is_excluded(path, root):
                        continue
                    handler = self.handler_for(path)
                    if handler:
                        yield path, handler

    def scan(self) -> ScanReport:
        """One pass over the folders. Safe to call from several threads."""
        with self._lock:
            report = ScanReport()
            present: set[str] = set()
            now = time.time()
            for path, handler in self._walk():
                key = str(path)
                try:
                    st = path.stat()
                except OSError:
                    continue
                present.add(key)
                sig = [st.st_mtime_ns, st.st_size]
                previous = self.seen.get(key)
                if previous and previous.get("sig") == sig:
                    continue
                # A future mtime (clock skew, copied files) isn't "being written".
                if 0 <= now - st.st_mtime < self.settle_seconds:
                    continue  # still being written; picked up on a later pass
                if st.st_size > self.max_file_bytes:
                    report.errors[key] = f"larger than {self.max_file_bytes // (1024 * 1024)} MB"
                    self.seen[key] = {"sig": sig, "ids": previous.get("ids", []) if previous else [],
                                      "handler": handler.name}
                    continue
                try:
                    items = handler.ingest(path)
                except Exception as exc:  # one unreadable file must not stop the watcher
                    report.errors[key] = str(exc) or type(exc).__name__
                    # Remember the signature so a broken file isn't retried every
                    # pass; it is retried as soon as it changes.
                    self.seen[key] = {"sig": sig, "ids": previous.get("ids", []) if previous else [],
                                      "handler": handler.name}
                    continue
                if getattr(items, "warning", ""):
                    report.warnings[key] = items.warning
                new_ids = [it.id for it in items]
                if items:
                    self.on_index(items)
                    if getattr(items, "after_index", None):
                        items.after_index()
                self.seen[key] = {"sig": sig, "ids": new_ids if handler.remove_on_delete else [],
                                  "handler": handler.name}
                if previous and handler.remove_on_delete:
                    self._remove(set(previous.get("ids", [])) - set(new_ids))
                (report.updated if previous else report.indexed).append(key)
                report.items += len(items)

            watched = [str(f) for f in self.folders if f.is_dir()]
            for key in list(self.seen):
                if key in present:
                    continue
                # A file still on disk but no longer matched (newly excluded,
                # handler removed) is dropped from the index too.
                if not any(key.startswith(root + os.sep) for root in watched):
                    continue  # its folder is unplugged or unwatched: keep it
                entry = self.seen.pop(key)
                self._remove(entry.get("ids", []))
                report.removed.append(key)

            if report.changed or report.errors:
                self._save_state()
            return report

    def run(self, interval: float = 10.0, stop: threading.Event | None = None,
            on_report: Callable[[ScanReport], None] | None = None) -> None:
        """Scan every `interval` seconds until `stop` is set."""
        stop = stop or threading.Event()
        while not stop.is_set():
            try:
                report = self.scan()
                if on_report:
                    on_report(report)
            except Exception as exc:  # keep the background thread alive
                print(f"FindThat watcher: scan failed: {exc}", file=sys.stderr)
            stop.wait(interval)

    def start(self, interval: float = 10.0,
              on_report: Callable[[ScanReport], None] | None = None) -> tuple[threading.Thread, threading.Event]:
        """Run in a daemon thread. Set the returned event to stop it."""
        stop = threading.Event()
        thread = threading.Thread(target=self.run, args=(interval, stop, on_report),
                                  name="findthat-watcher", daemon=True)
        thread.start()
        return thread, stop


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ingestion.watcher",
        description="Watch folders and index new documents, screenshots and Chrome exports.",
    )
    parser.add_argument("folders", nargs="+", help="folders to watch, e.g. ~/Documents ~/Downloads")
    parser.add_argument("--once", action="store_true", help="scan once and exit")
    parser.add_argument("--interval", type=float, default=10.0, help="seconds between scans")
    parser.add_argument("--exclude", action="append", default=[], metavar="PATTERN",
                        help="file or folder name pattern to skip (repeatable)")
    parser.add_argument("--state", default=str(DEFAULT_STATE), help="where to remember seen files")
    args = parser.parse_args(argv)

    def show(items: list[Item]) -> None:
        for it in items[:3]:
            where = f" · {it.location}" if it.location else ""
            print(f"  + [{it.source_type}] {it.title}{where}")
        if len(items) > 3:
            print(f"    … and {len(items) - 3} more")

    def show_removed(ids: list[str]) -> None:
        print(f"  - removed {len(ids)} item(s)")

    watcher = Watcher(args.folders, show, show_removed, state_path=args.state,
                      exclude=args.exclude, settle_seconds=0 if args.once else 2.0)
    names = ", ".join(h.name for h in watcher.handlers)
    print(f"Watching {', '.join(map(str, watcher.folders))} for: {names}")

    def report(r: ScanReport) -> None:
        if r.changed or r.errors:
            print(r.summary())
            for path, err in r.errors.items():
                print(f"  skipped {path}: {err}")
            for path, note in r.warnings.items():
                print(f"  warning {path}: {note}")

    if args.once:
        report(watcher.scan())
        return 0
    try:
        watcher.run(args.interval, on_report=report)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
