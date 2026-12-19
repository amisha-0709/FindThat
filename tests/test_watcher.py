import json
import os
import time

import pytest

from ingestion.watcher import Handler, Watcher, default_handlers
from storage.models import Item


class FakeIndex:
    """Stands in for the storage layer: records what the watcher sends."""

    def __init__(self):
        self.items: dict[str, Item] = {}
        self.removed: list[str] = []

    def upsert(self, items):
        for it in items:
            self.items[it.id] = it

    def delete(self, ids):
        self.removed += ids
        for i in ids:
            self.items.pop(i, None)

    def contents(self):
        return sorted(it.content for it in self.items.values())


@pytest.fixture
def setup(tmp_path):
    folder = tmp_path / "watched"
    folder.mkdir()
    index = FakeIndex()

    def make(**kw):
        kw.setdefault("state_path", tmp_path / "state.json")
        kw.setdefault("settle_seconds", 0)
        return Watcher([folder], index.upsert, index.delete, **kw)

    return folder, index, make


def bump(path):
    """Give a file a clearly newer mtime (some filesystems have coarse clocks)."""
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))


def test_new_files_are_indexed_once(setup):
    folder, index, make = setup
    (folder / "a.txt").write_text("alpha")
    (folder / "sub").mkdir()
    (folder / "sub" / "b.md").write_text("beta")
    w = make()
    report = w.scan()
    assert len(report.indexed) == 2 and report.items == 2
    assert index.contents() == ["alpha", "beta"]
    again = w.scan()
    assert not again.changed and again.items == 0


def test_changed_file_replaces_its_old_chunks(setup):
    folder, index, make = setup
    path = folder / "notes.txt"
    path.write_text("first paragraph\n\n" + "x. " * 600)  # two chunks
    w = make()
    w.scan()
    assert len(index.items) == 2
    path.write_text("rewritten")
    bump(path)
    report = w.scan()
    assert report.updated == [str(path.resolve())]
    assert index.contents() == ["rewritten"]
    assert len(index.removed) == 1  # the chunk that no longer exists


def test_deleted_file_is_removed_from_the_index(setup):
    folder, index, make = setup
    (folder / "gone.txt").write_text("temporary")
    w = make()
    w.scan()
    (folder / "gone.txt").unlink()
    report = w.scan()
    assert len(report.removed) == 1
    assert index.items == {}


def test_hidden_env_and_excluded_files_are_never_read(setup):
    folder, index, make = setup
    (folder / ".ssh").mkdir()
    (folder / ".ssh" / "notes.txt").write_text("secret")
    (folder / ".hidden.txt").write_text("secret")
    (folder / "prod.env").write_text("secret")
    (folder / "private").mkdir()
    (folder / "private" / "diary.txt").write_text("secret")
    (folder / "report.crdownload").write_text("partial")
    (folder / "ok.txt").write_text("fine")
    make(exclude=["private"]).scan()
    assert index.contents() == ["fine"]


def test_state_survives_a_restart(setup, tmp_path):
    folder, index, make = setup
    (folder / "a.txt").write_text("alpha")
    make().scan()
    state = json.loads((tmp_path / "state.json").read_text())
    assert list(state["files"]) == [str((folder / "a.txt").resolve())]
    # A new watcher (e.g. after restarting the app) doesn't index it again,
    # but still notices that it was deleted while the app was closed.
    (folder / "a.txt").unlink()
    report = make().scan()
    assert not report.indexed and len(report.removed) == 1


def test_files_still_being_written_wait_for_the_next_pass(setup):
    folder, index, make = setup
    (folder / "download.txt").write_text("just saved")
    w = make(settle_seconds=60)
    assert not w.scan().changed
    past = time.time() - 120
    os.utime(folder / "download.txt", (past, past))
    assert w.scan().indexed


def test_broken_file_is_reported_and_not_retried_until_it_changes(setup):
    folder, index, make = setup
    bad = folder / "bad.pdf"
    bad.write_bytes(b"junk")
    w = make()
    first = w.scan()
    assert list(first.errors) == [str(bad.resolve())]
    assert not w.scan().errors  # not retried every pass
    bad.write_text("still junk")
    bump(bad)
    assert w.scan().errors  # retried once it changed


def test_custom_handlers_plug_in(setup):
    folder, index, make = setup
    (folder / "shot.png").write_bytes(b"png")

    def fake_screenshot(path):
        return [Item(source_type="screenshot", title=path.name, content="purple website",
                     original_reference=str(path), id="shot_1")]

    w = make(handlers=[])
    w.add_handler(Handler("screenshot", lambda p: p.suffix == ".png", fake_screenshot))
    w.scan()
    assert index.contents() == ["purple website"]


def test_snapshot_handlers_keep_items_when_the_file_is_deleted(setup):
    folder, index, make = setup
    export = folder / "findthat-export-history.json"
    export.write_text("{}")

    def fake_history(path):
        return [Item(source_type="history", title="LangGraph", id="hist_1")]

    w = make(handlers=[Handler("chrome export", lambda p: p.name.startswith("findthat-export"),
                               fake_history, remove_on_delete=False)])
    w.scan()
    export.unlink()
    w.scan()
    assert "hist_1" in index.items  # clearing Downloads doesn't erase history


def test_unwatched_folder_keeps_its_items(setup, tmp_path):
    folder, index, make = setup
    (folder / "a.txt").write_text("alpha")
    make().scan()
    # Same state file, but the folder is no longer watched (e.g. USB drive unplugged).
    report = Watcher([tmp_path / "elsewhere"], index.upsert, index.delete,
                     state_path=tmp_path / "state.json", settle_seconds=0).scan()
    assert not report.removed and index.contents() == ["alpha"]


def test_background_thread_indexes_and_stops(setup):
    folder, index, make = setup
    w = make()
    thread, stop = w.start(interval=0.05)
    (folder / "late.txt").write_text("arrived later")
    deadline = time.time() + 5
    while not index.items and time.time() < deadline:
        time.sleep(0.05)
    stop.set()
    thread.join(timeout=2)
    assert index.contents() == ["arrived later"]
    assert not thread.is_alive()


def test_default_handlers_include_documents():
    names = [h.name for h in default_handlers()]
    assert "document" in names


def test_screenshots_stay_local_unless_the_user_opted_in(setup, monkeypatch):
    import sys
    import types

    calls = []
    fake = types.ModuleType("ingestion.screenshots")
    fake.SUPPORTED_SUFFIXES = {".png"}

    class Result:
        def __init__(self, items, errors):
            self.items, self.errors, self.warnings = items, errors, {}

    def process_screenshots(paths, *, consent=False):
        [path] = paths
        calls.append(consent)
        if path.name == "broken.png":
            return Result([], {str(path): "cannot identify image"})
        return Result([Item(source_type="screenshot", title=path.name, content="purple site",
                            id="shot_" + path.stem)], {})

    fake.process_screenshots = process_screenshots
    monkeypatch.setitem(sys.modules, "ingestion.screenshots", fake)

    folder, index, make = setup
    (folder / "shot.png").write_bytes(b"png")
    (folder / "broken.png").write_bytes(b"png")
    report = make().scan()
    assert calls == [False, False]  # background indexing never assumes consent
    assert index.contents() == ["purple site"]
    assert list(report.errors) == [str((folder / "broken.png").resolve())]

    calls.clear()
    (folder / "new.png").write_bytes(b"png")
    make(screenshot_consent=True).scan()
    assert calls == [True]


def test_deleting_one_copy_keeps_an_identical_copy_searchable(setup):
    folder, index, make = setup
    (folder / "a").mkdir()
    (folder / "b").mkdir()
    for d in ("a", "b"):
        (folder / d / "shot.png").write_bytes(b"same bytes")

    def by_content(path):  # like screenshots: id comes from the file's bytes
        return [Item(source_type="screenshot", title="shot", content="purple site",
                     id="shot_" + path.read_bytes().hex()[:8])]

    w = make(handlers=[Handler("screenshot", lambda p: p.suffix == ".png", by_content)])
    w.scan()
    (folder / "b" / "shot.png").unlink()
    w.scan()
    assert index.contents() == ["purple site"]
    (folder / "a" / "shot.png").unlink()
    w.scan()
    assert index.items == {}


def test_screenshot_fallback_warnings_are_reported(setup, monkeypatch):
    import sys
    import types

    fake = types.ModuleType("ingestion.screenshots")
    fake.SUPPORTED_SUFFIXES = {".png"}

    class Result:
        items = [Item(source_type="screenshot", title="s", content="text", id="shot_w")]
        errors = {}
        warnings = {"x": "vision failed, used local OCR"}

    fake.process_screenshots = lambda paths, consent=False: Result()
    monkeypatch.setitem(sys.modules, "ingestion.screenshots", fake)
    folder, index, make = setup
    (folder / "s.png").write_bytes(b"png")
    report = make().scan()
    assert list(report.warnings.values()) == ["vision failed, used local OCR"]
    assert index.contents() == ["text"]


def test_suggested_folders_only_lists_existing_ones(tmp_path, monkeypatch):
    from ingestion.watcher import suggested_folders

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Pictures" / "Screenshots").mkdir(parents=True)
    assert suggested_folders() == [tmp_path / "Downloads", tmp_path / "Pictures" / "Screenshots"]


def test_real_modules_work_together(tmp_path):
    """Documents, a Chrome export and a screenshot in one watched folder."""
    import shutil
    from pathlib import Path

    from PIL import Image

    repo = Path(__file__).resolve().parent.parent
    folder = tmp_path / "Downloads"
    shutil.copytree(repo / "demo_data" / "documents", folder)
    shutil.copy(repo / "demo_data" / "sample_history_export.json",
                folder / "findthat-export-history-2026-12-19 (1).json")
    Image.new("RGB", (64, 64), (110, 60, 200)).save(folder / "purple.png")
    index = FakeIndex()
    w = Watcher([folder], index.upsert, index.delete, state_path=None, settle_seconds=0)
    if not any(h.name == "screenshot" for h in w.handlers):
        pytest.skip("screenshot module not importable")
    w.handlers = [h if h.name != "screenshot" else Handler(
        "screenshot", h.matches,
        # Same module, with OCR stubbed so the test doesn't need the OCR models.
        lambda p: __import__("ingestion.screenshots", fromlist=["x"]).process_screenshots(
            [p], ocr=lambda image: "").items) for h in w.handlers]
    report = w.scan()
    assert not report.errors
    kinds = {it.source_type for it in index.items.values()}
    assert kinds == {"file", "history", "screenshot"}
    shot = next(i for i in index.items.values() if i.source_type == "screenshot")
    assert "purple" in shot.visual_attributes


def test_forget_keeps_a_removed_file_out_until_it_changes(setup):
    folder, index, make = setup
    path = folder / "private.txt"
    path.write_text("do not show this")
    w = make()
    w.scan()
    w.forget(path)
    assert index.items == {}
    assert not w.scan().changed  # not re-indexed on the next pass
    assert index.items == {}
    path.write_text("edited later")
    bump(path)
    w.scan()
    assert index.contents() == ["edited later"]
