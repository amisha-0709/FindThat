"""Browser history import.

Accepts the JSON written by the FindThat Chrome extension
({"history": [{"url", "title", "lastVisitTime", "visitCount"}, ...]}) or a bare
list of such entries. Chrome's history API has no page content or screenshots,
so history is searchable by title, URL words and visit time.
"""

from __future__ import annotations

from datetime import datetime

from ingestion.browser import clean_url, domain_of, from_millis, indexable, load_json, stable_id, url_words
from storage.models import Item


def _visit_count(value) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError, OverflowError):
        return 1


def parse_history(data) -> list[Item]:
    payload = load_json(data)
    entries = payload.get("history", []) if isinstance(payload, dict) else payload
    items: dict[str, Item] = {}
    if not isinstance(entries, list):
        return []
    for entry in entries:
        if not isinstance(entry, dict):
            continue  # skip damaged entries instead of failing the whole import
        url = clean_url(str(entry.get("url") or "").strip())
        if not indexable(url):
            continue
        when = from_millis(entry.get("lastVisitTime")) or datetime.now()
        title = str(entry.get("title") or "").strip() or domain_of(url)
        visits = _visit_count(entry.get("visitCount"))
        domain = domain_of(url)
        # Optional page text, if the opt-in page-capture feature supplied it.
        page_text = str(entry.get("text") or "").strip()
        item = Item(
            source_type="history",
            title=title,
            content="\n".join(p for p in (url_words(url), page_text) if p),
            description=f"Visited {visits} time{'s' if visits != 1 else ''} on {domain}",
            tags=[domain] if domain else [],
            timestamp=when.isoformat(timespec="seconds"),
            original_reference=url,
            id=stable_id("hist", url),
        )
        items[item.id] = item  # last occurrence of a URL wins
    return list(items.values())
