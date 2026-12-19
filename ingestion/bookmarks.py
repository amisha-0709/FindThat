"""Bookmark import.

Accepts either
- the JSON written by the FindThat Chrome extension
  ({"bookmarks": [{"url", "title", "dateAdded", "folder"}, ...]}), or
- Chrome's own "Bookmarks" file from the profile folder ({"roots": {...}}),
  for people who would rather not install the extension.
"""

from __future__ import annotations

from datetime import datetime

from ingestion.browser import (
    clean_url, domain_of, from_millis, from_webkit, indexable, load_json, stable_id, url_words,
)
from storage.models import Item


def _make_item(url: str, title: str, when: datetime | None, folder: str) -> Item:
    url = clean_url(url)
    domain = domain_of(url)
    title = title.strip() or domain
    tags = [t for t in (domain, *[f.lower() for f in folder.split(" / ") if f]) if t]
    return Item(
        source_type="bookmark",
        title=title,
        content=url_words(url),
        description=f"Bookmarked in {folder}" if folder else "Bookmarked",
        tags=list(dict.fromkeys(tags)),
        timestamp=(when or datetime.now()).isoformat(timespec="seconds"),
        original_reference=url,
        id=stable_id("bm", url),
    )


def _walk_chrome_tree(node: dict, path: list[str], out: list[Item]) -> None:
    if not isinstance(node, dict):
        return
    if node.get("type") == "url":
        url = str(node.get("url") or "")
        if indexable(url):
            out.append(_make_item(url, str(node.get("name") or ""),
                                  from_webkit(node.get("date_added")), " / ".join(path)))
        return
    name = str(node.get("name") or "")
    child_path = path + [name] if name else path
    children = node.get("children")
    for child in children if isinstance(children, list) else []:
        _walk_chrome_tree(child, child_path, out)


def parse_bookmarks(data) -> list[Item]:
    payload = load_json(data)
    items: list[Item] = []
    if isinstance(payload, dict) and "roots" in payload:  # Chrome's Bookmarks file
        roots = payload["roots"]
        for root in roots.values() if isinstance(roots, dict) else []:
            if isinstance(root, dict):
                _walk_chrome_tree(root, [], items)
    else:
        entries = payload.get("bookmarks", []) if isinstance(payload, dict) else payload
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue  # skip damaged entries instead of failing the whole import
            url = str(entry.get("url") or "").strip()
            if indexable(url):
                items.append(_make_item(url, str(entry.get("title") or ""),
                                        from_millis(entry.get("dateAdded")),
                                        str(entry.get("folder") or "")))
    # The same URL bookmarked twice becomes one item.
    return list({it.id: it for it in items}.values())
