"""The fast paths under SearchEngine: keyword index, entity links, stored
vectors, query cache, NumPy store and background vision enrichment."""

from datetime import datetime

import numpy as np
import pytest
from PIL import Image

from search import embeddings
from search.enrich import Enricher
from search.ranking import Doc, keyword_hits
from search.retrieval import SearchEngine
from storage.database import Database
from storage.entities import extract, query_candidates, site_of
from storage.models import Item
from storage.vector_store import NumpyVectorStore

NOW = datetime(2026, 12, 20, 12, 0)


@pytest.fixture(autouse=True)
def hashing_embedder(monkeypatch):
    monkeypatch.setenv("FINDTHAT_EMBEDDER", "hash")
    embeddings.get_embedder.cache_clear()
    yield
    embeddings.get_embedder.cache_clear()


def make(title, source="file", when="2026-12-18T10:00:00", **kw) -> Item:
    return Item(source_type=source, title=title, timestamp=when, **kw)


TEXTS = [
    "AI Engineering Internships at Acme Labs", "Python and LangGraph agents",
    "Bookmarked the React jobs board", "C++ build notes", "Prize pool ₹50,000 for the hackathon",
    "Regression on housing prices", "Data pipelines with pandas", "machine learning course",
]
KEYWORDS = ["internship", "intern", "ai", "python", "langgraph", "bookmark", "job", "jobs",
            "c++", "₹50,000", "hackathon", "regress", "housing prices", "pipeline", "learning", "zzz"]


def test_keyword_index_finds_everything_keyword_hits_accepts():
    db = Database(":memory:")
    items = [make(t, id=f"i{n}") for n, t in enumerate(TEXTS)]
    db.upsert(items)
    for kw in KEYWORDS:
        want = {it.id for it in items
                if keyword_hits(kw, (d := Doc.of(it)).tokens, d.text)}
        got = set(db.keyword_candidates([kw]))
        assert want <= got, kw


def test_keyword_index_follows_updates_deletes_and_clear():
    db = Database(":memory:")
    db.upsert([make("React tutorial", id="a")])
    db.upsert([make("Vue guide", id="a")])
    assert db.keyword_candidates(["react"]) == [] and db.keyword_candidates(["vue"]) == ["a"]
    db.delete(["a"])
    assert db.keyword_candidates(["vue"]) == []
    db.upsert([make("Python notes", id="b")])
    db.clear()
    assert db.keyword_candidates(["python"]) == [] and db.entities_named(["python"]) == {}


def test_older_databases_get_their_keyword_index_filled(tmp_path):
    db = Database(tmp_path / "f.db")
    db.upsert([make("LangGraph notes", id="a")])
    with db.conn:
        db.conn.execute("DELETE FROM items_fts")  # as if made before the index existed
    db.conn.close()
    assert Database(tmp_path / "f.db").keyword_candidates(["langgraph"]) == ["a"]


def test_strange_queries_never_crash():
    e = SearchEngine(None)
    e.index([make("C++ and ₹50,000", id="a")])
    for q in ['"', "AND OR NOT", "c++ (", "*", "₹50,000", "near(", "   "]:
        e.search(q, now=NOW)


def test_search_reads_only_candidates_and_never_embeds_items(monkeypatch):
    calls = []
    e = SearchEngine(None)
    e.index([make(f"Filler note {i} about gardening", id=f"f{i}") for i in range(50)]
            + [make("Quarterly revenue report", id="rev")])
    real = e.embedder.encode
    monkeypatch.setattr(e.embedder, "encode", lambda texts: calls.append(len(texts)) or real(texts))
    monkeypatch.setattr(e.db, "all", lambda: pytest.fail("search read every item"))
    first = e.search("revenue", now=NOW)
    assert first.results[0].item.id == "rev"
    assert calls == [1]  # the query only: keyword-only candidates reuse stored vectors
    e.search("  Revenue ", now=NOW)
    assert calls == [1]  # same query again: from the cache


def test_entity_links_connect_sources_and_explain():
    e = SearchEngine(None)
    e.index([
        make("Screenshot 2026-12-15", source="screenshot", id="shot",
             content="AI Engineering Intern at Acme Labs. Python, LangGraph."),
        make("Careers", source="history", id="page", content="Open roles at Acme Labs",
             original_reference="https://acme.example/careers"),
    ])
    hits = e.db.entity_items(["acme labs"])
    assert set(hits) == {"shot", "page"}
    results = e.search("acme labs langgraph", now=NOW).results
    assert results[0].item.id == "shot"


def test_entities_on_too_many_items_are_ignored():
    e = SearchEngine(None)
    e.index([make(f"Design landing page {i}", id=f"d{i}") for i in range(60)])
    assert e.db.entity_items(["design"]) == {}  # on every item: says nothing


def test_entity_extraction():
    item = Item(source_type="history", title="Careers at Acme Labs",
                content="We use Python, C++ and LangGraph. Go to the docs.",
                tags=["jobs"], visual_attributes=["blue"],
                original_reference="https://www.Acme.example/jobs?id=1")
    labels = {label for label, _ in extract(item)}
    assert {"Python", "C++", "LangGraph", "jobs", "blue", "acme.example", "Acme Labs", "Go"} <= labels
    assert site_of("file:///tmp/a.pdf") == ""
    assert "power bi" in query_candidates("my Power BI dashboard")


def test_numpy_store_replace_delete_and_stored_similarities(tmp_path):
    store = NumpyVectorStore(tmp_path, "t")
    eye = np.eye(4, dtype=np.float32)
    store.add(["a", "b", "c"], eye[:3], ["file", "history", "file"])
    store.add(["b"], eye[3:4], ["bookmark"])          # replaced in place
    assert store.count() == 3 and next(iter(store.query(eye[3], 1))) == "b"
    store.delete(["a"])                                 # the last row moves into the gap
    assert set(store.ids) == {"b", "c"} and next(iter(store.query(eye[2], 1))) == "c"
    assert list(store.query(eye[2], 5, "bookmark")) == ["b"]
    assert store.similarities(["c", "b", "gone"], eye[2]) == {"c": 1.0, "b": 0.0}
    again = NumpyVectorStore(tmp_path, "t")
    assert set(again.ids) == {"b", "c"} and next(iter(again.query(eye[2], 1))) == "c"


def test_enricher_replaces_ocr_entry_and_caches_vision(tmp_path, monkeypatch):
    img = tmp_path / "shots" / "Screenshot 2026-12-15 at 10.00.00.png"
    img.parent.mkdir()
    Image.new("RGB", (200, 100), "white").save(img)
    monkeypatch.setattr("ingestion.screenshots.local_ocr", lambda image: "blurry ocr text")
    calls = []

    def vision(data):
        calls.append(1)
        return {"text": "AI Engineering Intern", "summary": "Job post for an AI intern",
                "topics": ["Internship"], "title": "Acme job post"}

    engine = SearchEngine(tmp_path / "data")
    enricher = Enricher(engine, vision=vision, wait_seconds=2, poll_seconds=0.01)
    from ingestion.watcher import Watcher
    Watcher([img.parent], on_index=engine.index, on_remove=engine.remove, state_path=None,
            settle_seconds=0, screenshot_consent=True, enrich=enricher.submit).scan()
    (item,) = [i for i in engine.db.all() if i.source_type == "screenshot"]
    assert item.content == "blurry ocr text" and not calls  # searchable before any cloud call
    enricher.start()
    enricher.drain()
    (item,) = [i for i in engine.db.all() if i.source_type == "screenshot"]
    assert item.title == "Acme job post" and calls == [1]
    assert enricher.process(img) and calls == [1] and enricher.cache_hits == 1  # cached
    enricher.stop()


def test_without_consent_nothing_is_queued(tmp_path, monkeypatch):
    Image.new("RGB", (50, 50), "white").save(tmp_path / "a.png")
    monkeypatch.setattr("ingestion.screenshots.local_ocr", lambda image: "some text")
    queued = []
    engine = SearchEngine(None)
    from ingestion.watcher import Watcher
    Watcher([tmp_path], on_index=engine.index, state_path=None, settle_seconds=0,
            screenshot_consent=False, enrich=queued.append).scan()
    assert queued == [] and engine.db.count() == 1


def test_keyword_cap_never_crowds_out_the_remembered_dates(monkeypatch):
    monkeypatch.setattr("search.retrieval.KEYWORD_CANDIDATES", 5)
    monkeypatch.setattr("search.retrieval.SEMANTIC_CANDIDATES", 0)  # keyword path only
    e = SearchEngine(None)
    # Ten old reports that match "report" better than the one from yesterday.
    e.index([make("report report report notes", id=f"old{i}", when="2026-01-0%dT10:00:00" % (i % 9 + 1))
              for i in range(10)]
            + [make("Weekly report", id="new", when="2026-12-19T09:00:00")])
    r = e.search("report from yesterday", now=NOW)
    assert r.relaxed_filters == [] and [x.item.id for x in r.results] == ["new"]


def test_enrichment_is_queued_only_after_the_ocr_entry_is_stored(tmp_path, monkeypatch):
    Image.new("RGB", (50, 50), "white").save(tmp_path / "a.png")
    monkeypatch.setattr("ingestion.screenshots.local_ocr", lambda image: "ocr")
    order = []
    from ingestion.watcher import Watcher
    w = Watcher([tmp_path], on_index=lambda items: order.append("stored"), state_path=None,
                settle_seconds=0, screenshot_consent=True, enrich=lambda p: order.append("queued"))
    w.scan()
    (tmp_path / "a.png").touch()  # re-saved with the same bytes: indexed again
    import os
    os.utime(tmp_path / "a.png", (1, 1))
    w.scan()
    assert order == ["stored", "queued", "stored", "queued"]


def test_quick_search_is_keyword_only_one_per_document():
    from search.retrieval import SearchEngine
    engine = SearchEngine(None)
    engine.index([
        Item(id="c1", parent_id="doc", source_type="file", title="visa.docx", content="Schengen visa photos"),
        Item(id="c2", parent_id="doc", source_type="file", title="visa.docx", content="visa hotel booking"),
        Item(id="h1", source_type="history", title="Visa rules", content="visa"),
        Item(id="x", source_type="history", title="Cricket scores", content="match"),
    ])
    got = [i.id for i in engine.quick_search("visa")]
    assert set(got) in ({"c1", "h1"}, {"c2", "h1"}) and len(got) == 2
    assert [i.id for i in engine.quick_search("visa", source_filter="history")] == ["h1"]
    assert "x" not in [i.id for i in engine.quick_search("visa")]


def test_related_prefers_shared_entities_and_skips_own_document():
    from search.retrieval import SearchEngine
    engine = SearchEngine(None)
    engine.index([
        Item(id="job", source_type="screenshot", title="Acme Labs internship",
             content="Build agents with LangGraph at Acme Labs"),
        Item(id="job2", parent_id="job_doc", source_type="file", title="offer.pdf",
             content="Acme Labs offer letter"),
        Item(id="job3", parent_id="job_doc", source_type="file", title="offer.pdf",
             content="Acme Labs joining date"),
        Item(id="lg", source_type="bookmark", title="LangGraph docs", content="graphs of agents"),
        Item(id="pasta", source_type="history", title="Pasta recipe", content="tomato basil"),
    ])
    related = [i.id for i in engine.related("job")]
    assert "pasta" not in related and "lg" in related
    assert len({i for i in related if i in ("job2", "job3")}) == 1  # one per document
    assert "job3" not in [i.id for i in engine.related("job2")]  # never its own document
    assert engine.related("missing") == []


def test_transcribe_reads_from_memory_and_tidies_the_text():
    from search import voice

    class FakeModel:
        def transcribe(self, audio, **kw):
            self.audio, self.kw = audio, kw
            said = [(0.0, "  the hackathon page "), (2.0, "from last week. "),
                    (voice.MAX_SECONDS + 1, "and much later")]
            return iter([type("S", (), {"start": at, "text": text}) for at, text in said]), None

    m = FakeModel()
    assert voice.transcribe(b"wav-bytes", model=m) == "the hackathon page from last week"
    assert m.audio.read() == b"wav-bytes"  # a BytesIO: never written to disk
    assert m.kw["vad_filter"] is True and "clip_timestamps" not in m.kw
    assert voice.transcribe(b"", model=m) == ""


def test_desktop_transcribes_with_the_shared_model(monkeypatch):
    import numpy as np

    from desktop.voice import SAMPLE_RATE, Transcriber
    from search import voice

    class FakeModel:
        def transcribe(self, audio, **kw):
            self.audio, self.kw = audio, kw
            return iter([type("S", (), {"text": " open the second one.", "start": 0.0})]), None

    m = FakeModel()
    monkeypatch.setattr(voice, "_model", lambda: m)
    monkeypatch.delenv("FINDTHAT_VOICE_LANGUAGE", raising=False)
    samples = np.zeros(SAMPLE_RATE, dtype=np.float32)

    assert Transcriber().transcribe(samples) == "open the second one"
    assert m.audio is samples  # straight from memory
    assert m.kw["language"] == "en"

    monkeypatch.setenv("FINDTHAT_VOICE_LANGUAGE", "hi")
    Transcriber().transcribe(samples)
    assert m.kw["language"] == "hi"


def test_desktop_reports_a_model_that_cannot_load(monkeypatch):
    import numpy as np
    import pytest

    from desktop.voice import SAMPLE_RATE, Transcriber, VoiceError
    from search import voice

    def fail():
        raise OSError("offline")

    monkeypatch.setattr(voice, "_model", fail)
    monkeypatch.setenv("FINDTHAT_WHISPER_MODEL", "tiny")
    with pytest.raises(VoiceError, match="'tiny'.*offline"):
        Transcriber().transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
