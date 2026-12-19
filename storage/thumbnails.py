"""Small preview images for screenshot results.

Made once when a screenshot is indexed, so the results page never decodes and
sends full-size screenshots (often the slowest part of showing results).
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from storage.models import Item

log = logging.getLogger(__name__)

MAX_SIZE = 320
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def path_for(item_id: str, thumbs_dir: Path) -> Path:
    return Path(thumbs_dir) / f"{_SAFE.sub('_', item_id)}.webp"


def make(item: Item, thumbs_dir: Path) -> Path | None:
    """Write the preview for a screenshot item; None if it isn't one or the
    image can't be read. Never raises: a missing preview only costs speed."""
    if item.source_type != "screenshot" or not item.original_reference:
        return None
    source = Path(item.original_reference)
    target = path_for(item.id, thumbs_dir)
    try:
        if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
            return target
        from PIL import Image

        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source) as image:
            image.thumbnail((MAX_SIZE, MAX_SIZE))
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            tmp = target.with_suffix(".tmp.webp")
            image.save(tmp, "WEBP", quality=80)
        tmp.replace(target)
        return target
    except Exception as exc:  # unreadable or moved image, no WebP support, ...
        log.debug("No thumbnail for %s (%s)", source, exc)
        return None


def remove(item_id: str, thumbs_dir: Path) -> None:
    path_for(item_id, thumbs_dir).unlink(missing_ok=True)


def remove_all(thumbs_dir: Path) -> None:
    shutil.rmtree(thumbs_dir, ignore_errors=True)
