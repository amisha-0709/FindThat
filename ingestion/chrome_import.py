"""One entry point for any Chrome file a user imports.

    from ingestion.chrome_import import parse_chrome_file
    items = parse_chrome_file(uploaded_bytes)   # -> list[Item]

It recognises the extension's history export, its bookmark export, a combined
export with both, and Chrome's own Bookmarks file. The storage/search layer
indexes the returned items; this module stores nothing itself.

Preview an export from the command line:

    python -m ingestion.chrome_import findthat-export-history-2026-12-19.json
"""

from __future__ import annotations

import sys
from collections import Counter

from ingestion.bookmarks import parse_bookmarks
from ingestion.browser import load_json
from ingestion.history import parse_history
from storage.models import Item


class UnrecognisedExport(ValueError):
    pass


def parse_chrome_file(data) -> list[Item]:
    """Parse any supported Chrome file. Raises only UnrecognisedExport on bad input."""
    try:
        payload = load_json(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise UnrecognisedExport(f"not a JSON file: {exc}") from exc
    try:
        return _parse_payload(payload)
    except UnrecognisedExport:
        raise
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        raise UnrecognisedExport(f"damaged export: {exc}") from exc


def _parse_payload(payload) -> list[Item]:
    if isinstance(payload, dict) and "roots" in payload:
        return parse_bookmarks(payload)
    if isinstance(payload, dict) and ("history" in payload or "bookmarks" in payload):
        items: list[Item] = []
        if "history" in payload:
            items += parse_history({"history": payload["history"]})
        if "bookmarks" in payload:
            items += parse_bookmarks({"bookmarks": payload["bookmarks"]})
        return items
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        if "lastVisitTime" in payload[0] or "visitCount" in payload[0]:
            return parse_history(payload)
        if "dateAdded" in payload[0] or "folder" in payload[0]:
            return parse_bookmarks(payload)
    raise UnrecognisedExport(
        "expected a FindThat extension export or Chrome's Bookmarks file"
    )


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    # Titles can hold characters the console encoding lacks (e.g. ₹ on Windows
    # when output is piped); print a replacement character instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    status = 0
    for path in argv:
        try:
            with open(path, "rb") as fh:
                items = parse_chrome_file(fh.read())
        except (OSError, UnrecognisedExport) as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            status = 1
            continue
        counts = Counter(it.source_type for it in items)
        print(f"{path}: {len(items)} items " + ", ".join(f"{k}={v}" for k, v in counts.items()))
        for it in sorted(items, key=lambda i: i.timestamp, reverse=True)[:5]:
            print(f"  {it.timestamp[:16]}  [{it.source_type}] {it.title}  <{it.original_reference}>")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
