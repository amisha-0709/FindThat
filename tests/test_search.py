import sys
import types
from datetime import datetime, timedelta

import numpy as np
import pytest
from PIL import Image

from search.embeddings import HashingEmbedder
from search.enrich import Enricher
from search.hybrid import keyword_only, rrf, search
from storage.entities import extract, query_candidates, site_of
from storage.index import Index
from storage.models import Item
from storage.vector_store import NumpyVectorStore

NOW = datetime(2026, 12, 19, 10, 0)


class CountingEmbedder(HashingEmbedder):
    calls = 0

    def encode(self, texts):
        CountingEmbedder.calls += 1
        return super().encode(texts)


def ts(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")


@pytest.fixture
def index(tmp_path):
    idx = Index(tmp_path / "data", embedder=HashingEmbedder())
    idx.upsert([
        Item(id="shot_job", source_type="screenshot", title="Screenshot 2026-12-15",
             content="AI Engineering Intern at Acme Labs. Python, LangGraph, n8n.",
             visual_attributes=["purple"], timestamp=ts(4)),
        Item(id="hist_job", source_type="history",
             title="AI Engineering Intern — Acme Labs Careers",
             original_reference="https://www.acme.example/careers/ai-intern", timestamp=ts(5)),
        Item(id="doc_reg_0000", parent_id="doc_reg", source_type="file", title="housing.pdf",
             content="Linear regression on housing prices.", location="page 1", timestamp=ts(40)),
        Item(id="doc_reg_0001", parent_id="doc_reg", source_type="file", title="housing.pdf",
             content="Regression residuals and housing features.", location="page 2", timestamp=ts(40)),
        Item(id="bm_react", source_type="bookmark", title="React tutorial",
             content="Learn React hooks", original_reference="https://react.example/learn",
             timestamp=ts(1)),
    ])
    yield idx
    idx.db.close()


def test_hybrid_search_finds_the_screenshot_and_says_why(index):
    r = search(index, "AI internship screenshot I saw last week mentioning Python and LangGraph", now=NOW)
    assert [x.item.id for x in r.results] == ["shot_job"]  # only screenshots, only recent
    why = " ".join(r.results[0].why)
    assert "LangGraph" in why and "Python" in why and "last week" in why
    assert set(r.results[0].matched_by) >= {"keyword", "entity"}
    assert r.timings["total"] >= 0


def test_items_found_by_several_retrievers_rank_first(index):
    r = search(index, "acme labs python", now=NOW)
    assert r.results[0].item.id == "shot_job"


def test_entity_links_connect_sources(index):
    # The history page never says "LangGraph"; its title names Acme Labs, like the screenshot.
    hits = index.db.entity_items(["acme labs"])
    assert {"hist_job"} <= set(hits)


def test_document_chunks_are_grouped(index):
    r = search(index, "housing regression", now=NOW)
    assert [x.item.parent_id for x in r.results].count("doc_reg") == 1


def test_date_filters(index):
    assert search(index, "housing regression yesterday", now=NOW).results == []
    assert search(index, "react tutorial yesterday", now=NOW).results[0].item.id == "bm_react"


def test_query_of_only_filters_lists_newest(index):
    r = search(index, "bookmarks from yesterday", now=NOW)
    assert [x.item.id for x in r.results] == ["bm_react"]


def test_keyword_only_matches_word_prefixes(index):
    r = keyword_only(index, "langg", now=NOW)
    assert r.results and r.results[0].item.id == "shot_job"


def test_keyword_index_follows_updates_and_deletes(index):
    index.upsert([Item(id="bm_react", source_type="bookmark", title="Vue guide", timestamp=ts(1))])
    assert "bm_react" not in index.db.keyword(["react"])
    assert "bm_react" in index.db.keyword(["vue"])
    index.delete(["bm_react"])
    assert index.db.keyword(["vue"]) == {}
    assert "bm_react" not in index.db.entity_items(["react"])
    index.clear()
    assert index.db.keyword(["python"]) == {} and index.db.entities_named(["python"]) == {}


def test_strange_queries_never_crash(index):
    for q in ['"', "AND OR NOT", "c++ (", "*", "₹50,000", "   "]:
        search(index, q, now=NOW)
        keyword_only(index, q, now=NOW)


def test_query_embeddings_are_cached(tmp_path):
    idx = Index(None, embedder=CountingEmbedder(), make_thumbnails=False)
    idx.upsert([Item(source_type="file", title="a", content="python notes")])
    before = CountingEmbedder.calls
    idx.semantic("python")
    idx.semantic("  Python ")
    assert CountingEmbedder.calls == before + 1


def test_rrf_rewards_agreement():
    scores = rrf({"a": ["x", "y"], "b": ["y", "z"]})
    assert max(scores, key=scores.get) == "y"


def test_entity_extraction():
    item = Item(source_type="history", title="Careers at Acme Labs",
                content="We use Python, C++ and LangGraph. Go to the docs.",
                tags=["jobs"], visual_attributes=["blue"],
                original_reference="https://www.Acme.example/jobs?id=1")
    labels = {label for label, _ in extract(item)}
    assert {"Python", "C++", "LangGraph", "jobs", "blue", "acme.example", "Acme Labs"} <= labels
    assert "Go" in labels  # written "Go"; "go" in lower case would not count
    assert site_of("file:///tmp/a.pdf") == ""
    assert "power bi" in query_candidates("my Power BI dashboard")


def test_numpy_store_add_replace_delete_and_filters(tmp_path):
    store = NumpyVectorStore(tmp_path, "t")
    eye = np.eye(4, dtype=np.float32)
    store.add(["a", "b", "c"], eye[:3], ["file", "history", "file"])
    store.add(["b"], eye[3:4], ["bookmark"])          # replace in place
    assert store.count() == 3
    assert next(iter(store.query(eye[3], 1))) == "b"
    store.delete(["a"])                                 # last row moves into the gap
    assert store.ids() == {"b", "c"}
    assert next(iter(store.query(eye[2], 1))) == "c"
    assert list(store.query(eye[2], 5, source_types=["bookmark"])) == ["b"]
    assert list(store.query(eye[2], 5, allowed={"b"})) == ["b"]
    assert store.query(eye[2], 5, allowed=set()) == {}
    again = NumpyVectorStore(tmp_path, "t")             # saved to disk
    assert again.ids() == {"b", "c"} and next(iter(again.query(eye[2], 1))) == "c"


def test_screenshot_thumbnails_are_made_and_removed(tmp_path):
    img = tmp_path / "shot.png"
    Image.new("RGB", (1600, 900), "purple").save(img)
    idx = Index(tmp_path / "data", embedder=HashingEmbedder())
    idx.upsert([Item(id="shot_1", source_type="screenshot", title="s", original_reference=str(img))])
    thumb = idx.thumbnail("shot_1")
    assert thumb.exists()
    with Image.open(thumb) as t:
        assert max(t.size) <= 320
    idx.delete(["shot_1"])
    assert not thumb.exists()


def test_enricher_replaces_ocr_entry_and_caches_vision(tmp_path, monkeypatch):
    img = tmp_path / "Screenshot 2026-12-15 at 10.00.00.png"
    Image.new("RGB", (200, 100), "white").save(img)
    monkeypatch.setattr("ingestion.screenshots.local_ocr", lambda image: "blurry ocr text")
    calls = []

    def vision(data):
        calls.append(1)
        return {"text": "AI Engineering Intern", "summary": "Job post for an AI intern",
                "topics": ["Internship"], "title": "Acme job post"}

    idx = Index(tmp_path / "data", embedder=HashingEmbedder())
    enricher = Enricher(idx, vision=vision, wait_seconds=2, poll_seconds=0.01)
    from ingestion.watcher import Watcher
    w = Watcher([tmp_path], on_index=idx.upsert, on_remove=idx.delete, state_path=None,
                settle_seconds=0, screenshot_consent=True, enrich=enricher.submit)
    w.scan()
    (item,) = idx.all("screenshot")
    assert item.content == "blurry ocr text" and not calls  # searchable before any cloud call
    enricher.start()
    enricher.drain()
    (item,) = idx.all("screenshot")
    assert item.title == "Acme job post" and calls == [1]
    assert enricher.process(img) and calls == [1]            # second time: from the cache
    assert enricher.cache_hits == 1
    enricher.stop()


def test_without_consent_nothing_is_queued(tmp_path, monkeypatch):
    img = tmp_path / "a.png"
    Image.new("RGB", (50, 50), "white").save(img)
    monkeypatch.setattr("ingestion.screenshots.local_ocr", lambda image: "")
    queued = []
    idx = Index(None, embedder=HashingEmbedder())
    from ingestion.watcher import Watcher
    Watcher([tmp_path], on_index=idx.upsert, state_path=None, settle_seconds=0,
            screenshot_consent=False, enrich=queued.append).scan()
    assert queued == [] and len(idx.all("screenshot")) == 1
