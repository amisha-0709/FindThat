"""The hybrid RAG pipeline: image understanding, rank fusion, reranking, the
relevance gate, cited answers and the new date phrases. Offline: the image
model, reranker and Gemini are small fakes with the same interface."""

from datetime import datetime

import numpy as np
import pytest
from PIL import Image

from search.answer import Answer, answer_question, choose_sources, is_question
from search.query_parser import parse_query
from search.rerank import rrf
from search.retrieval import SearchEngine, _about_pictures
from storage.models import Item

NOW = datetime(2026, 12, 19, 10)  # a Saturday
CONCEPTS = ["coffee", "cat", "beach", "invoice"]


class FakeImageModel:
    """Sees the concept in the file name, as CLIP would see it in the pixels."""
    name = "fake-clip"

    def __init__(self):
        self.encoded = []

    def _vec(self, text: str) -> np.ndarray:
        v = np.array([1.0 if c in text.lower() else 0.0 for c in CONCEPTS] + [0.3])
        return (v / np.linalg.norm(v)).astype(np.float32)

    def encode_images(self, paths):
        self.encoded += list(paths)
        return np.stack([self._vec(str(p).rsplit("/", 1)[-1]) for p in paths])

    def encode_text(self, texts):
        return np.stack([self._vec(t) for t in texts])

    def labels(self, vector):
        return [c for c, x in zip(CONCEPTS, vector) if x > 0.5]


class FakeReranker:
    """Relevance = share of query words in the passage."""
    def __init__(self):
        self.calls = 0

    def scores(self, query, passages):
        self.calls += 1
        words = {w for w in query.lower().split() if len(w) > 3}
        return [len(words & set(p.lower().split())) / max(1, len(words)) for p in passages]


def photo(folder, name):
    path = folder / name
    Image.new("RGB", (64, 48), (120, 80, 40)).save(path)
    return Item(id=f"shot_{name}", source_type="screenshot", title=path.stem,
                original_reference=str(path), timestamp="2026-12-17T09:00:00")


@pytest.fixture
def images():
    return FakeImageModel()


@pytest.fixture
def engine(images):
    eng = SearchEngine(None, image_model=images, reranker=None, background_backfill=False)
    eng.index([
        Item(id="visa", source_type="file", title="travel_checklist.docx",
             content="Schengen visa appointment on 14 January. Bring passport photos.",
             timestamp="2026-12-10T10:00:00"),
        Item(id="kafka", source_type="history", title="Exactly-once delivery in Apache Kafka",
             content="Idempotent producers", original_reference="https://blog.example/kafka",
             timestamp="2026-11-19T10:00:00"),
    ])
    return eng


def test_photo_without_text_gets_labels_and_is_found(engine, images, tmp_path):
    engine.index([photo(tmp_path, "IMG_coffee_2031.jpg"), photo(tmp_path, "IMG_cat_2040.jpg")])
    stored = engine.db.get("shot_IMG_coffee_2031.jpg")
    assert "coffee" in stored.tags  # a label, so keyword search and the "why" line work
    response = engine.search("I have an image with coffee on it", now=NOW)
    assert response.results[0].item.id == "shot_IMG_coffee_2031.jpg"
    assert response.results[0].reasons[0] == "Picture shows coffee"
    assert response.timings["image"] >= 0 and "total" in response.timings


def test_image_retriever_runs_only_for_picture_queries(engine, tmp_path):
    engine.index([photo(tmp_path, "IMG_beach.jpg")])
    assert _about_pictures(parse_query("photo from the beach"))
    assert _about_pictures(parse_query("purple job post"))  # a colour describes a picture
    assert not _about_pictures(parse_query("kafka exactly once"))
    assert not _about_pictures(parse_query("beach pdf"))  # documents only
    assert "shot_IMG_beach.jpg" not in [h.item.id for h in engine.search("kafka", now=NOW).results]


def test_removed_and_cleared_images_leave_the_image_index(engine, tmp_path):
    engine.index([photo(tmp_path, "IMG_coffee.jpg")])
    assert engine.image_vectors.count() == 1
    engine.remove(["shot_IMG_coffee.jpg"])
    assert engine.image_vectors.count() == 0
    engine.index([photo(tmp_path, "IMG_coffee.jpg")])
    engine.clear()
    assert engine.image_vectors.count() == 0


def test_older_screenshots_are_backfilled_on_start(tmp_path, images):
    plain = SearchEngine(tmp_path / "data", image_model=None, background_backfill=False)
    plain.index([photo(tmp_path, "IMG_coffee.jpg")])
    plain.db.conn.close()
    again = SearchEngine(tmp_path / "data", image_model=images, background_backfill=False)
    assert again.image_vectors.count() == 1
    assert "coffee" in again.db.get("shot_IMG_coffee.jpg").tags


def test_unreadable_image_is_still_indexed_by_text(engine, tmp_path, images):
    bad = tmp_path / "broken_coffee.png"
    bad.write_bytes(b"not an image")
    calls = []

    def flaky(paths):
        calls.append(list(paths))
        if any("broken" in str(p) for p in paths):
            raise OSError("cannot identify image file")
        return FakeImageModel.encode_images(images, paths)

    images.encode_images = flaky
    good = photo(tmp_path, "IMG_cat.jpg")
    report = engine.index([Item(id="broken", source_type="screenshot", title="broken_coffee",
                                original_reference=str(bad)), good])
    assert report.indexed == 2 and engine.image_vectors.count() == 1
    assert len(calls) == 3  # the batch, then one by one


def test_nonsense_shows_nothing_but_keeps_the_closest(engine):
    response = engine.search("xylophone repair manual", now=NOW)
    assert response.results == []
    assert len(response.hidden) <= 3


def test_gate_can_be_turned_off_for_measuring(engine):
    engine.stages["gate"] = False
    assert engine.search("xylophone repair manual", now=NOW).results


def test_reranker_reorders_and_supports_the_gate(images):
    reranker = FakeReranker()
    eng = SearchEngine(None, image_model=None, reranker=reranker, background_backfill=False)
    eng.index([Item(id=f"d{i}", source_type="file", title=f"notes {i}",
                    content="visa photos passport" if i == 3 else "visa office hours")
               for i in range(5)])
    response = eng.search("visa passport photos", now=NOW)
    assert reranker.calls == 1
    assert response.results[0].item.id == "d3"
    assert "rerank" in response.results[0].parts and "first_stage" in response.results[0].parts


def test_rrf_rewards_agreement_between_lists():
    fused = rrf([["a", "b", "c"], ["b", "a"], ["b"]])
    assert max(fused, key=fused.get) == "b"
    assert rrf([]) == {}


def test_answers_need_consent_and_cite_sources(engine):
    results = engine.search("when is my visa appointment?", now=NOW).results
    prompts = []

    def fake_gemini(prompt):
        prompts.append(prompt)
        return "Your Schengen visa appointment is on 14 January [1]."

    assert answer_question("when is my visa appointment?", results, consent=False,
                           generate=fake_gemini) is None
    assert prompts == []  # nothing was sent
    reply = answer_question("when is my visa appointment?", results, consent=True,
                            generate=fake_gemini, reranker=FakeReranker())
    assert isinstance(reply, Answer) and reply.found and reply.cited == [1]
    assert reply.sources[0].item.id == "visa"
    sent = prompts[0]
    assert "[1] travel_checklist.docx" in sent and "14 January" in sent
    assert len(sent) < 5000  # short passages, never whole files


def test_answer_says_when_the_memory_has_nothing(engine):
    results = engine.search("kafka", now=NOW).results
    reply = answer_question("who won the 1983 world cup?", results, consent=True,
                            generate=lambda p: "Not in your memory.")
    assert reply is not None and not reply.found and reply.cited == []


def test_sources_are_the_most_relevant_results(engine):
    results = engine.search("visa kafka", now=NOW).results
    picked = choose_sources("idempotent producers", results, FakeReranker())
    assert picked[0].item.id == "kafka"


@pytest.mark.parametrize("text, expected", [
    ("when is my visa appointment?", True), ("what did the internship ask for", True),
    ("hackathon prize", False), ("visa?", True),
])
def test_is_question(text, expected):
    assert is_question(text) is expected


@pytest.mark.parametrize("text, start, end", [
    ("pdf from tuesday", "2026-12-15", "2026-12-16"),
    ("on saturday", "2026-12-19", "2026-12-20"),
    ("last saturday", "2026-12-12", "2026-12-13"),
    ("screenshot in march", "2026-03-01", "2026-04-01"),
    ("in may 2025", "2025-05-01", "2025-06-01"),
    ("march 14 invoice", "2026-03-14", "2026-03-15"),
    ("14th of jan", "2026-01-14", "2026-01-15"),
    ("on the 14th", "2026-12-14", "2026-12-15"),
    ("in december", "2026-12-01", "2026-12-19"),
])
def test_weekdays_months_and_days(text, start, end):
    q = parse_query(text, now=NOW)
    assert q.date_start.date().isoformat() == start and q.date_end.date().isoformat() == end


@pytest.mark.parametrize("text", ["may I see the report", "march forward", "the 2nd draft"])
def test_month_words_alone_are_not_dates(text):
    assert parse_query(text, now=NOW).date_start is None


def test_a_bare_weekday_is_not_a_date():
    assert parse_query("registration closes friday", now=NOW).date_start is None
    assert parse_query("black friday sale", now=NOW).date_start is None
    assert parse_query("pdf from friday", now=NOW).date_start is not None


def test_an_answer_that_cites_nothing_is_not_shown(engine):
    results = engine.search("visa appointment").results
    reply = answer_question("what is the capital of peru?", results, consent=True,
                            generate=lambda prompt: "The capital of Peru is Lima.")
    assert reply.text == "Not in your memory." and not reply.found and reply.cited == []
