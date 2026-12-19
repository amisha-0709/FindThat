import threading
from pathlib import Path

import numpy as np
import pytest

from search.embeddings import HashingEmbedder
from storage.database import Database
from storage.index import Index
from storage.models import Item

DEMO = Path(__file__).resolve().parent.parent / "demo_data"
BACKENDS = ["numpy", "chromadb"]


def make_index(path, backend, **kw):
    if backend == "chromadb":
        pytest.importorskip("chromadb")
    index = Index(path, embedder=HashingEmbedder(), prefer_chroma=backend == "chromadb", **kw)
    assert index.backend == backend
    return index


def doc_chunks(parent, texts, ref="/docs/regression.pdf"):
    return [Item(source_type="file", title="regression.pdf", content=t,
                 original_reference=ref, location=f"page {n + 1}", parent_id=parent,
                 id=f"{parent}_{n:04d}", timestamp="2026-12-10T09:00:00")
            for n, t in enumerate(texts)]


def page(url, title, ts="2026-12-15T10:00:00", source="history"):
    return Item(source_type=source, title=title, original_reference=url,
                id=f"hist_{abs(hash(url))}", timestamp=ts)


@pytest.fixture(params=BACKENDS)
def index(request, tmp_path):
    return make_index(tmp_path / "data", request.param)


def test_items_round_trip_with_every_field(index):
    item = Item(source_type="screenshot", title="AI Internship", content="Python, n8n, LangGraph",
                description="Job listing with a blue background", tags=["AI", "internship"],
                visual_attributes=["blue"], timestamp="2026-12-18T10:30:00",
                original_reference="screenshots/job.png", id="shot_1")
    assert index.upsert([item]) == 1
    assert index.get("shot_1") == item
    assert len(index) == 1


def test_semantic_search_finds_the_right_item(index):
    index.upsert(doc_chunks("doc_reg", ["Linear regression explained with a housing price example",
                                         "Residuals and R-squared"]))
    index.upsert([page("https://linear.app", "Linear - purple project management tool"),
                  page("https://news.example/cricket", "Cricket scores today")])
    hits = index.semantic("regression housing example", k=3)
    assert next(iter(hits)) == "doc_reg_0000"
    only_history = index.semantic("project management", k=5, source_type="history")
    assert only_history and all(i.startswith("hist_") for i in only_history)
    assert index.semantic("   ") == {}


def test_reindexing_a_shorter_document_drops_its_old_chunks(index):
    index.upsert(doc_chunks("doc_a", ["one", "two", "three"]))
    index.upsert(doc_chunks("doc_b", ["other document"], ref="/docs/other.txt"))
    index.upsert(doc_chunks("doc_a", ["only one now"]))
    assert sorted(i.id for i in index.all()) == ["doc_a_0000", "doc_b_0000"]
    assert index.get("doc_a_0000").content == "only one now"
    assert index.vectors.ids() == {"doc_a_0000", "doc_b_0000"}


def test_remove_takes_out_the_whole_document(index):
    index.upsert(doc_chunks("doc_a", ["one", "two"]) + [page("https://a.example", "A")])
    removed = index.remove("doc_a_0001")
    assert removed == ["doc_a_0000", "doc_a_0001"]
    assert [i.source_type for i in index.all()] == ["history"]
    assert index.remove("missing") == []


def test_delete_and_clear(index):
    a, b = page("https://a.example", "A"), page("https://b.example", "B")
    index.upsert([a, b])
    assert index.delete([a.id, a.id, "missing"]) == 1
    assert [i.id for i in index.all()] == [b.id]
    index.clear()
    assert len(index) == 0 and index.vectors.count() == 0
    assert index.semantic("B") == {}


def test_exclusions_remove_existing_items_and_block_new_ones(index):
    index.upsert([page("https://mybank.example/statement", "Statement"),
                  page("https://linear.app", "Linear")])
    index.upsert(doc_chunks("doc_med", ["blood test"], ref="/home/me/Documents/Medical/report.pdf"))
    assert index.add_exclusion("MyBank.example") == 1
    assert index.add_exclusion("/Documents/Medical/") == 1
    assert index.upsert([page("https://mybank.example/login", "Login")]) == 0
    assert [i.title for i in index.all()] == ["Linear"]
    assert index.exclusions() == ["MyBank.example", "/Documents/Medical/"]
    index.add_exclusion("mybank.example")  # case-insensitive duplicate
    assert len(index.exclusions()) == 2
    index.remove_exclusion("MYBANK.EXAMPLE")
    assert index.upsert([page("https://mybank.example/login", "Login")]) == 1
    with pytest.raises(ValueError):
        index.add_exclusion("  ")


def test_counts_count_a_document_once(index):
    index.upsert(doc_chunks("doc_a", ["one", "two", "three"]) +
                 [page("https://a.example", "A"), page("https://b.example", "B", source="bookmark")])
    assert index.counts() == {"screenshot": 0, "file": 1, "history": 1, "bookmark": 1}


def test_bad_source_type_is_rejected_before_anything_is_written(index):
    good = page("https://a.example", "A")
    bad = page("https://b.example", "B")
    bad.source_type = "email"
    with pytest.raises(ValueError):
        index.upsert([good, bad])
    assert len(index) == 0


@pytest.mark.parametrize("backend", BACKENDS)
def test_index_survives_a_restart(tmp_path, backend):
    first = make_index(tmp_path / "data", backend)
    first.upsert(doc_chunks("doc_a", ["regression with housing data"]))
    first.add_exclusion("secret.example")
    del first
    again = make_index(tmp_path / "data", backend)
    assert [i.id for i in again.all()] == ["doc_a_0000"]
    assert again.exclusions() == ["secret.example"]
    assert "doc_a_0000" in again.semantic("housing regression")


@pytest.mark.parametrize("backend", BACKENDS)
def test_reconcile_repairs_drift_between_the_stores(tmp_path, backend):
    index = make_index(tmp_path / "data", backend)
    index.upsert([page("https://a.example", "A"), page("https://b.example", "B")])
    a_id = page("https://a.example", "A").id
    # Simulate a crash: a vector lost, and a stray vector with no row.
    index.vectors.delete([a_id])
    index.vectors.add(["ghost"], np.ones((1, index.embedder.dim), dtype=np.float32), ["history"])
    assert "ghost" not in index.semantic("anything", k=10)  # strays never reach results
    assert index.reconcile() == (1, 1)
    assert index.vectors.ids() == {i.id for i in index.all()}
    assert index.reconcile() == (0, 0)


def test_models_get_separate_vector_collections(tmp_path):
    class Small(HashingEmbedder):
        name = "small-model"

    big = Index(tmp_path, embedder=HashingEmbedder(512), prefer_chroma=False)
    big.upsert([page("https://a.example", "A")])
    small = Index(tmp_path, embedder=Small(64), prefer_chroma=False)
    # Switching model: same rows, vectors rebuilt at the new size on open.
    assert small.vectors.count() == 1 and small.vectors.matrix.shape == (1, 64)
    assert big.vectors.matrix.shape == (1, 512)


def test_concurrent_writers_from_the_watcher_and_the_app(tmp_path):
    index = make_index(tmp_path / "data", "numpy")

    def writer(n):
        for k in range(20):
            index.upsert([page(f"https://site{n}.example/{k}", f"Page {n}-{k}")])

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(index) == 80 and index.vectors.count() == 80


def test_database_batches_large_id_lists():
    db = Database(":memory:")
    items = [Item(source_type="history", title=str(n), id=f"h{n}") for n in range(1200)]
    db.upsert(items)
    assert len(db.get_many(i.id for i in items)) == 1200
    assert db.delete(i.id for i in items) == 1200


def test_chrome_imports_index_end_to_end(tmp_path):
    from ingestion.chrome_import import parse_chrome_file

    index = make_index(tmp_path / "data", "numpy")
    for name in ("sample_history_export.json", "sample_bookmarks_export.json"):
        index.upsert(parse_chrome_file((DEMO / name).read_bytes()))
    assert index.counts()["history"] > 0 and index.counts()["bookmark"] > 0
    top = index.get(next(iter(index.semantic("LangGraph agent orchestration", k=1))))
    assert "LangGraph" in top.title
