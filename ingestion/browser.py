"""Shared helpers for browser history and bookmark imports (spec, Module C)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlparse

SKIP_SCHEMES = ("chrome:", "chrome-extension:", "about:", "edge:", "file:", "javascript:", "data:")

# Chrome's own Bookmarks file stores dates as microseconds since 1601-01-01 UTC.
_WEBKIT_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def load_json(data: bytes | str | dict | list):
    if isinstance(data, (dict, list)):
        return data
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return json.loads(data)


def stable_id(prefix: str, url: str) -> str:
    """Re-importing the same URL updates the existing item instead of duplicating it."""
    return f"{prefix}_{hashlib.sha1(url.encode()).hexdigest()[:16]}"


def indexable(url: str) -> bool:
    return bool(url) and not url.lower().startswith(SKIP_SCHEMES)


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def url_words(url: str) -> str:
    """Readable words from a URL, e.g. '/jobs/ai-engineering-intern' -> 'jobs ai engineering intern'."""
    parsed = urlparse(url)
    text = unquote(f"{parsed.netloc} {parsed.path} {parsed.query}")
    text = re.sub(r"\b(www|com|org|net|html?|php|aspx?)\b", " ", text)
    return re.sub(r"[^A-Za-z0-9₹$]+", " ", text).strip()


def from_millis(ms: float | int | None) -> datetime | None:
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(float(ms) / 1000)
    except (OverflowError, OSError, ValueError):
        return None


def from_webkit(value: str | int | None) -> datetime | None:
    if not value:
        return None
    try:
        utc = _WEBKIT_EPOCH + timedelta(microseconds=int(value))
        return utc.astimezone().replace(tzinfo=None)  # to naive local time
    except (OverflowError, ValueError, OSError):
        return None
