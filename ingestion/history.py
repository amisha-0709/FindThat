"""Browser history import.

Accepts the JSON written by the FindThat Chrome extension
({"history": [{"url", "title", "lastVisitTime", "visitCount"}, ...]}) or a bare
list of such entries. Chrome's history API has no page content or screenshots,
so history is searchable by title, URL words and visit time.
"""

from __future__ import annotations

from datetime import datetime

from ingestion.browser import domain_of, from_millis, indexable, load_json, stable_id, url_words
from storage.models import Item


def parse_history(data) -> list[Item]:
    payload = load_json(data)
    entries = payload.get("history", []) if isinstance(payload, dict) else payload
    items: dict[str, Item] = {}
    for entry in entries or []:
        url = (entry.get("url") or "").strip()
        if not indexable(url):
            continue
        when = from_millis(entry.get("lastVisitTime")) or datetime.now()
        title = (entry.get("title") or "").strip() or domain_of(url)
        visits = int(entry.get("visitCount") or 1)
        domain = domain_of(url)
        # Optional page text, if the opt-in page-capture feature supplied it.
        page_text = (entry.get("text") or "").strip()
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
