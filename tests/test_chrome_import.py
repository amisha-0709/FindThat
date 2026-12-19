import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ingestion.bookmarks import parse_bookmarks
from ingestion.browser import from_webkit, url_words
from ingestion.chrome_import import UnrecognisedExport, parse_chrome_file
from ingestion.history import parse_history

DEMO = Path(__file__).resolve().parent.parent / "demo_data"


def ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def test_history_entries_become_items():
    items = parse_history({"history": [
        {"url": "https://jobs.example.com/ai-engineering-intern", "title": "AI Intern",
         "lastVisitTime": ms("2026-12-12T18:42:00"), "visitCount": 3},
    ]})
    [item] = items
    assert item.source_type == "history"
    assert item.title == "AI Intern"
    assert item.original_reference == "https://jobs.example.com/ai-engineering-intern"
    assert item.timestamp == "2026-12-12T18:42:00"
    assert "ai engineering intern" in item.content
    assert item.description == "Visited 3 times on jobs.example.com"
    assert item.tags == ["jobs.example.com"]


def test_history_skips_browser_pages_and_dedupes_urls():
    items = parse_history([
        {"url": "chrome://settings/", "title": "Settings", "lastVisitTime": 1},
        {"url": "https://a.example/", "title": "Old title", "lastVisitTime": ms("2026-12-01T10:00:00")},
        {"url": "https://a.example/", "title": "New title", "lastVisitTime": ms("2026-12-02T10:00:00")},
    ])
    assert [i.title for i in items] == ["New title"]


def test_history_title_falls_back_to_domain():
    [item] = parse_history([{"url": "https://www.example.org/x", "title": "", "lastVisitTime": 0}])
    assert item.title == "example.org"


def test_reimport_keeps_the_same_id():
    entry = [{"url": "https://a.example/", "title": "A", "lastVisitTime": 1}]
    assert parse_history(entry)[0].id == parse_history(entry)[0].id


def test_extension_bookmarks_keep_folder_as_tags():
    [item] = parse_bookmarks({"bookmarks": [
        {"url": "https://example.com/agents", "title": "Building agents",
         "dateAdded": ms("2026-12-11T22:00:00"), "folder": "Bookmarks bar / AI agents"},
    ]})
    assert item.source_type == "bookmark"
    assert item.description == "Bookmarked in Bookmarks bar / AI agents"
    assert item.tags == ["example.com", "bookmarks bar", "ai agents"]
    assert item.timestamp == "2026-12-11T22:00:00"


def test_chrome_native_bookmarks_file():
    # 13416000000000000 µs after 1601-01-01 UTC is 2026-02-15 (approximately).
    native = {"roots": {
        "bookmark_bar": {"type": "folder", "name": "Bookmarks bar", "children": [
            {"type": "folder", "name": "Research", "children": [
                {"type": "url", "name": "Regression explained", "url": "https://example.com/regression",
                 "date_added": "13416000000000000"},
            ]},
            {"type": "url", "name": "Bookmarklet", "url": "javascript:alert(1)"},
        ]},
        "other": {"type": "folder", "name": "Other bookmarks", "children": []},
    }}
    [item] = parse_bookmarks(native)
    assert item.title == "Regression explained"
    assert item.description == "Bookmarked in Bookmarks bar / Research"
    assert item.dt.year == 2026


def test_webkit_dates_convert_to_local_time():
    # 2026-01-01T00:00:00Z in WebKit microseconds.
    value = (datetime(2026, 1, 1) - datetime(1601, 1, 1)).days * 86400 * 10**6
    expected = datetime(2026, 1, 1, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    assert from_webkit(value) == expected
    assert from_webkit(None) is None


def test_url_words():
    assert url_words("https://www.example.com/jobs/ai-intern?team=ml") == "example jobs ai intern team ml"


@pytest.mark.parametrize("name,kind,count", [
    ("sample_history_export.json", "history", 8),
    ("sample_bookmarks_export.json", "bookmark", 4),
])
def test_parse_chrome_file_detects_demo_exports(name, kind, count):
    items = parse_chrome_file((DEMO / name).read_bytes())
    assert len(items) == count
    assert {i.source_type for i in items} == {kind}


def test_parse_chrome_file_combined_export():
    data = json.dumps({
        "history": [{"url": "https://h.example/", "title": "H", "lastVisitTime": 1}],
        "bookmarks": [{"url": "https://b.example/", "title": "B", "dateAdded": 1}],
    })
    items = parse_chrome_file(data)
    assert sorted(i.source_type for i in items) == ["bookmark", "history"]


@pytest.mark.parametrize("data", [b"not json", b'{"something": "else"}', b"[]"])
def test_parse_chrome_file_rejects_other_files(data):
    with pytest.raises(UnrecognisedExport):
        parse_chrome_file(data)
