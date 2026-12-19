"""Everything the Streamlit page does that isn't drawing: importing uploads,
loading the demo data, opening originals and formatting results.

Kept apart from app.py so it can be tested without a browser.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image

from ingestion.chrome_import import UnrecognisedExport, parse_chrome_file
from ingestion.documents import SUPPORTED as DOCUMENT_EXTS
from ingestion.documents import UnsupportedDocument, ingest_document, ingest_upload
from ingestion.screenshots import SUPPORTED_SUFFIXES as IMAGE_EXTS
from ingestion.screenshots import process_screenshots
from search.ranking import humanize_age
from search.retrieval import SearchEngine
from storage.models import SOURCE_LABELS, Item

DATA_DIR = Path("data")
SCREENSHOT_DIR = DATA_DIR / "screenshots"
DEMO_DIR = Path(__file__).resolve().parent / "demo_data"
THUMB_PX = 480
ACCEPTED_UPLOADS = sorted({".json", *DOCUMENT_EXTS, *IMAGE_EXTS})


@dataclass
class ImportReport:
    indexed: int = 0
    files: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    warnings: dict[str, str] = field(default_factory=dict)

    def merge(self, other: "ImportReport") -> None:
        self.indexed += other.indexed
        self.files += other.files
        self.errors.update(other.errors)
        self.warnings.update(other.warnings)

    def summary(self) -> str:
        text = f"Indexed {self.indexed} item{'s' if self.indexed != 1 else ''} from {self.files} file{'s' if self.files != 1 else ''}"
        if self.errors:
            text += f", {len(self.errors)} skipped"
        return text


def _safe_name(name: str) -> str:
    name = Path(name).name  # never let an upload name pick a folder
    return re.sub(r"[^\w.\- ]+", "_", name).strip() or "upload"


def import_upload(engine: SearchEngine, name: str, data: bytes,
                  screenshot_consent: bool = False) -> ImportReport:
    """Index one uploaded file, whatever its kind. Never raises for bad files."""
    report = ImportReport()
    ext = Path(name).suffix.lower()
    try:
        if ext == ".json":
            items = parse_chrome_file(data)
        elif ext in DOCUMENT_EXTS:
            items = ingest_upload(data, name)
        elif ext in IMAGE_EXTS:
            # One folder per image content, so two uploads named "image.png"
            # never overwrite each other and the file name (often a date) is kept.
            folder = SCREENSHOT_DIR / hashlib.sha256(data).hexdigest()[:12]
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / _safe_name(name)
            target.write_bytes(data)
            result = process_screenshots([target], consent=screenshot_consent)
            report.warnings.update({name: w for w in result.warnings.values()})
            if result.errors:
                target.unlink(missing_ok=True)
                raise ValueError(next(iter(result.errors.values())))
            items = result.items
        else:
            raise ValueError(f"unsupported file type {ext or '(none)'}")
    except (UnrecognisedExport, UnsupportedDocument, ValueError, OSError) as exc:
        report.errors[name] = str(exc)
        return report
    report.indexed = engine.index(items).indexed
    report.files = 1
    return report


def load_demo(engine: SearchEngine) -> ImportReport:
    """Index the sample history, bookmarks and documents in demo_data/."""
    report = ImportReport()
    for path in sorted(DEMO_DIR.glob("*.json")):
        report.merge(import_upload(engine, path.name, path.read_bytes()))
    for path in sorted((DEMO_DIR / "documents").glob("*")):
        try:
            report.indexed += engine.index(ingest_document(path)).indexed
            report.files += 1
        except UnsupportedDocument as exc:
            report.errors[path.name] = str(exc)
    return report


def is_web(ref: str) -> bool:
    return ref.lower().startswith(("http://", "https://"))


def open_original(ref: str) -> bool:
    """Open a local file with the system's default app. Web links are opened
    by the browser itself (st.link_button), not here."""
    path = Path(ref)
    if is_web(ref) or not path.is_file():
        return False
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    return True


def preview(item: Item, limit: int = 260) -> str:
    """A short, single-paragraph glimpse of the content."""
    text = " ".join((item.content or item.description).split())
    if item.source_type in ("history", "bookmark"):
        text = item.description  # their content is only words from the URL
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def snippet(item: Item, keywords: list[str], limit: int = 260) -> str:
    """The part of the text where the first query word appears ("…the visa
    appointment on 14 January…"); the start of the text when none does."""
    text = " ".join((item.content or item.description).split())
    if item.source_type in ("history", "bookmark") or len(text) <= limit:
        return preview(item, limit)
    lower = text.lower()
    hits = [lower.find(k.lower()) for k in keywords if k and k.lower() in lower]
    if not hits or min(hits) < limit // 2:
        return preview(item, limit)
    start = text.rfind(" ", 0, max(0, min(hits) - limit // 3)) + 1
    piece = text[start:start + limit]
    if start + limit < len(text):
        piece = piece.rsplit(" ", 1)[0] + "…"
    return "…" + piece


def thumbnail(path: str, max_px: int = THUMB_PX) -> bytes | None:
    """A small JPEG of a screenshot for its result card (None if it is gone).
    Sent instead of the full image so a page of results stays light."""
    try:
        with Image.open(path) as img:
            img.thumbnail((max_px, max_px))
            out = io.BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=80)
            return out.getvalue()
    except (OSError, ValueError):
        return None


def meta_line(item: Item, now: datetime | None = None) -> str:
    parts = [SOURCE_LABELS.get(item.source_type, item.source_type)]
    try:
        parts.append(humanize_age(item.dt, now or datetime.now()))
    except ValueError:
        pass
    if item.location:
        parts.append(item.location)
    return " · ".join(parts)
