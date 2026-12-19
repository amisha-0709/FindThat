"""Storage, query parsing and hybrid search.

These tests use the offline hashing embedder so they run without downloading
a model; the real model is exercised by running the app.
"""

import importlib.util
import threading
from datetime import datetime
from pathlib import Path

import numpy as np

import pytest

from ingestion.chrome_import import parse_chrome_file
from search import embeddings
from search.query_parser import parse_query, resolve_date_label
from search.ranking import WEIGHTS
from search.retrieval import SearchEngine, is_excluded
from storage.database import Database
from storage.models import Item
from storage.vector_store import ChromaVectorStore, NumpyVectorStore

DEMO = Path(__file__).resolve().parent.parent / "demo_data"
NOW = datetime(2026, 12, 20, 12, 0)


@pytest.fixture(autouse=True)
def hashing_embedder(monkeypatch):
    monkeypatch.setenv("FINDTHAT_EMBEDDER", "hash")
    embeddings.get_embedder.cache_clear()
    yield
    embeddings.get_embedder.cache_clear()


def demo_items() -> list[Item]:
    items = []
    for f in sorted(DEMO.glob("*.json")):
        items += parse_chrome_file(f.read_bytes())
    return items


def make(title, source="file", when="2026-12-18T10:00:00", **kw) -> Item:
    return Item(source_type=source, title=title, timestamp=when, **kw)


@pytest.fixture
def engine():
    e = SearchEngine(None, prefer_chroma=False)
    e.index(demo_items())
    return e


# --- query parsing ----------------------------------------------------------

def test_weights_match_the_spec():
    assert WEIGHTS == {"semantic": 0.55, "keyword": 0.25, "temporal": 0.15, "metadata": 0.05}


def test_parse_dates_sources_colours():
    q = parse_query("that purple screenshot about pricing from 3 days ago", now=NOW)
    assert q.source_type == "screenshot"
    assert q.visual_attributes == ["purple"]
    assert q.date_label == "3_days_ago"
    assert q.date_start == datetime(2026, 12, 17) and q.date_end == datetime(2026, 12, 18)
    assert "pricing" in q.keywords and "screenshot" not in q.keywords


def test_vague_source_words_are_hints_not_filters_or_keywords():
    q = parse_query("website I visited last week about agents", now=NOW)
    assert q.source_type is None
    assert q.source_hints == ["history"]
    assert q.keywords == ["agents"]


@pytest.mark.parametrize("label,start,end", [
    ("yesterday", datetime(2026, 12, 19), datetime(2026, 12, 20)),
    ("last_3_days", datetime(2026, 12, 17), NOW),
    ("2_weeks_ago", datetime(2026, 12, 3), datetime(2026, 12, 10)),
    ("nonsense", None, None),
])
def test_resolve_date_label(label, start, end):
    assert resolve_date_label(label, NOW) == (start, end)


# --- storage ----------------------------------------------------------------

def test_database_round_trip_counts_and_delete():
    db = Database(":memory:")
    chunks = [make(f"Report p{i}", parent_id="doc1", id=f"c{i}", tags=["x"]) for i in range(3)]
    db.upsert(chunks + [make("Shot", "screenshot", id="s1", visual_attributes=["blue"])])
    assert db.get("s1").visual_attributes == ["blue"]
    assert db.counts() == {"screenshot": 1, "file": 1, "history": 0, "bookmark": 0}
    assert db.count() == 4
    assert sorted(db.related_ids("c1")) == ["c0", "c1", "c2"]
    assert db.delete([f"x{i}" for i in range(1200)] + ["s1"]) == 1  # beyond SQLite's limit


HAS_CHROMA = importlib.util.find_spec("chromadb") is not None


@pytest.mark.parametrize("store_cls", [
    NumpyVectorStore,
    pytest.param(ChromaVectorStore, marks=pytest.mark.skipif(
        not HAS_CHROMA, reason="chromadb is optional and not installed")),
])
def test_vector_stores_persist_filter_and_delete(tmp_path, store_cls):
    store = store_cls(tmp_path, "test")
    vecs = np.eye(3, dtype=np.float32)
    store.add(["a", "b", "c"], vecs, ["file", "history", "file"])
    store.add(["a"], vecs[:1], ["file"])  # re-adding updates, not duplicates
    assert store.count() == 3
    reopened = store_cls(tmp_path, "test")
    assert reopened.count() == 3
    hits = reopened.query(vecs[1], k=3, source_type="file")
    assert set(hits) == {"a", "c"}
    reopened.delete(["a"])
    assert reopened.count() == 2


# --- indexing ---------------------------------------------------------------

def test_reindexing_updates_instead_of_duplicating(engine):
    before = engine.counts()
    report = engine.index(demo_items())
    assert report.indexed == 12
    assert engine.counts() == before == {"screenshot": 0, "file": 0, "history": 8, "bookmark": 4}
    assert engine.vectors.count() == 12


def test_exclusions_skip_new_items_and_drop_old_ones(engine):
    assert engine.set_exclusions(["*acmelabs*"]) == 2
    report = engine.index([make("Payslip", original_reference="https://jobs.example-acmelabs.com/x")])
    assert (report.indexed, report.excluded) == (0, 1)
    assert not any("Acme" in s.item.title for s in engine.search("Acme Labs internship", now=NOW).results)


def test_items_without_text_are_not_indexed():
    e = SearchEngine(None, prefer_chroma=False)
    blank = make("x")
    blank.title = "  "
    assert e.index([blank]).empty == 1


def test_is_excluded_plain_words_and_globs():
    item = make("Bank statement", original_reference="https://mybank.example/stmt")
    assert is_excluded(item, ["BANK"])
    assert is_excluded(item, ["https://*.example/*"])
    assert not is_excluded(item, ["", "medical"])


# --- search -----------------------------------------------------------------

def test_finds_by_meaning_and_keywords_with_reasons(engine):
    top = engine.search("hackathon prize money", now=NOW).results[0]
    assert "Hackathon" in top.item.title
    assert any(r.startswith("Mentions hackathon") for r in top.reasons)
    assert top.strength in ("Strong match", "Good match", "Possible match")


def test_source_filter(engine):
    results = engine.search("AI intern", source_filter="bookmark", now=NOW).results
    assert results and {s.item.source_type for s in results} == {"bookmark"}


def test_date_filter_and_relaxing_it(engine):
    hits = engine.search("docs I read yesterday", now=NOW)
    assert hits.results and all(
        datetime(2026, 12, 18) <= s.item.dt <= datetime(2026, 12, 21) for s in hits.results)
    far = engine.search("docs from 300 days ago", now=NOW)
    assert far.relaxed_filters == ["date"] and far.results


def test_one_result_per_document_and_removing_the_whole_document():
    e = SearchEngine(None, prefer_chroma=False)
    e.index([make(f"Quarterly revenue report page {i}", parent_id="doc", id=f"p{i}",
                  location=f"page {i}") for i in range(3)])
    results = e.search("quarterly revenue", now=NOW).results
    assert len(results) == 1 and results[0].reasons[-1].startswith("Best section: page")
    assert e.remove_with_related("p1") == 3
    assert e.search("quarterly revenue", now=NOW).results == []


def test_empty_index_and_empty_query(engine):
    assert SearchEngine(None, prefer_chroma=False).search("anything").results == []
    assert engine.search("   ").results == []


def test_index_persists_across_restarts(tmp_path):
    SearchEngine(tmp_path, prefer_chroma=False).index(demo_items())
    reopened = SearchEngine(tmp_path, prefer_chroma=False)
    assert reopened.db.count() == reopened.vectors.count() == 12
    assert reopened.search("hackathon", now=NOW).results


def test_missing_vectors_are_rebuilt_on_start(tmp_path):
    SearchEngine(tmp_path, prefer_chroma=False).index(demo_items())
    (tmp_path / "vectors" / "vectors_hashing_fallback.npz").unlink()
    assert SearchEngine(tmp_path, prefer_chroma=False).vectors.count() == 12


def test_stale_vectors_are_dropped_on_start(tmp_path):
    e = SearchEngine(tmp_path, prefer_chroma=False)
    e.index(demo_items())
    e.db.delete([e.db.all()[0].id])  # as if the app stopped between the two deletes
    assert SearchEngine(tmp_path, prefer_chroma=False).vectors.count() == 11


def test_background_indexing_while_searching(engine):
    """The watcher calls index/remove from its own thread while the UI searches."""
    errors = []

    def writer():
        try:
            for i in range(30):
                engine.index([make(f"Note {i} about hackathon ideas", id=f"n{i}")])
                engine.remove([f"n{i - 1}"])
        except Exception as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    t = threading.Thread(target=writer)
    t.start()
    for _ in range(30):
        engine.search("hackathon", now=NOW)
    t.join()
    assert not errors
    assert engine.db.count() == engine.vectors.count() == 13
