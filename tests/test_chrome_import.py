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


# --- Hardening: credentials in URLs, damaged files, the preview command ---

from ingestion.browser import clean_url  # noqa: E402
from ingestion.chrome_import import main as preview_main  # noqa: E402
from ingestion.history import parse_history  # noqa: E402


def test_clean_url_drops_credentials_and_keeps_ordinary_params():
    url = "https://bob:hunter2@Host.example:8443/p?token=SECRET123&q=rust&api_key=K#access_token=T"
    assert clean_url(url) == "https://host.example:8443/p?q=rust"
    assert clean_url("https://www.youtube.com/watch?v=abc#t=30") == "https://www.youtube.com/watch?v=abc#t=30"
    assert clean_url("https://docs.example/guide#installation") == "https://docs.example/guide#installation"


def test_history_never_indexes_url_secrets():
    item = parse_history({"history": [{
        "url": "https://bob:hunter2@host.example/p?token=SECRET123", "title": ""}]})[0]
    stored = json.dumps(item.to_dict())
    assert "hunter2" not in stored and "SECRET123" not in stored and "bob" not in stored
    assert item.title == "host.example"
    assert item.tags == ["host.example"]


def test_bookmarks_never_index_url_secrets():
    native = {"roots": {"bookmark_bar": {"type": "folder", "name": "Bar", "children": [
        {"type": "url", "name": "Admin", "url": "https://u:pw@admin.example/?sig=XYZ"}]}}}
    item = parse_chrome_file(native)[0]
    stored = json.dumps(item.to_dict())
    assert "pw@" not in stored and "XYZ" not in stored
    assert item.original_reference == "https://admin.example/"


def test_damaged_entries_are_skipped_not_fatal():
    data = {"history": [
        "oops", None, {"url": "https://ok.example/", "visitCount": "x", "lastVisitTime": [1]},
        {"url": "https://ok2.example/", "visitCount": -3, "title": 5},
    ]}
    items = parse_chrome_file(data)
    assert sorted(i.original_reference for i in items) == ["https://ok.example/", "https://ok2.example/"]
    assert all("Visited 1 time " in i.description for i in items)


@pytest.mark.parametrize("data", [
    {"roots": "broken"},
    {"roots": {"bar": {"children": ["x", {"type": "url", "url": 7}]}}},
    {"bookmarks": "not a list"},
    [{"visitCount": 1, "url": None}],
])
def test_damaged_files_never_raise_anything_but_unrecognised(data):
    try:
        parse_chrome_file(data)
    except UnrecognisedExport:
        pass


def test_preview_survives_a_narrow_console_encoding(tmp_path, monkeypatch, capsys):
    import io
    import sys
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert preview_main([str(DEMO / "sample_history_export.json")]) == 0
    sys.stdout.flush()
    assert b"8 items" in raw.getvalue()


def test_preview_reports_missing_and_bad_files(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert preview_main([str(tmp_path / "missing.json"), str(bad)]) == 1
    err = capsys.readouterr().err
    assert "missing.json" in err and "bad.json: not a JSON file" in err
    assert "Traceback" not in err
