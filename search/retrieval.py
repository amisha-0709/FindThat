"""The search engine: indexing, deletion and hybrid retrieval over all sources.

    from search.retrieval import SearchEngine
    from ingestion.chrome_import import parse_chrome_file

    engine = SearchEngine("data")                 # SQLite + vectors under data/
    engine.index(parse_chrome_file(file_bytes))   # any list[Item] from any source
    for hit in engine.search("hackathon prize I saw last week").results:
        print(hit.score, hit.item.title, hit.reasons)

`index` and `remove` match the callbacks of the background watcher
(`on_index=engine.index, on_remove=engine.remove`), and every call is
thread-safe, so the watcher can index while the app searches.

Speed: a search never reads every item. Candidates come from three indexes
(vectors in memory, the SQLite FTS5 keyword index, entity links), only those
are loaded and scored, keyword-only candidates reuse their stored vectors
instead of being embedded again, and query vectors are cached.
`python scripts/bench.py` measures it.
"""

from __future__ import annotations

import fnmatch
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from search.embeddings import get_embedder
from search.query_parser import ParsedQuery, parse_query
import math

import numpy as np

from search.ranking import Doc, Scored, score_item
from search.rerank import get_reranker, rrf
from search.vision import get_image_model, is_image
from storage import entities as entity_extractor
from storage.database import Database
from storage.models import Item
from storage.vector_store import NumpyVectorStore, open_vector_store

log = logging.getLogger(__name__)

SEMANTIC_CANDIDATES = 200
KEYWORD_CANDIDATES = 500   # best BM25 matches considered for keyword scoring
ENTITY_CANDIDATES = 100
QUERY_CACHE_SIZE = 256
IMAGE_CANDIDATES = 50
IMAGE_MIN_SIMILARITY = 0.20    # CLIP text-image cosine; unrelated pairs sit near 0.13-0.20
IMAGE_FULL_SIMILARITY = 0.30   # ...and clear matches near 0.26-0.30
IMAGE_CLEAR_MATCH = 0.5        # image_score at which the picture alone justifies a result
RERANK_POOL = 10               # fused candidates the cross-encoder reads (~3 ms each)
RERANK_WEIGHT = 0.6            # final = 0.6 x reranker + 0.4 x first-stage score
# The relevance gate. Set on scripts/bench.py's labelled and no-answer queries:
# right answers keep a first-stage score >= 0.25 or some reranker support,
# while the best guess for a question with no answer scores ~0.07-0.19.
GATE_FIRST_STAGE = 0.25
GATE_RERANK = 0.02
BACKFILL_BATCH = 16
RELATED_MIN_SIMILARITY = 0.5  # "Related" by meaning only when clearly close
DATE_GRACE = timedelta(days=1)


@dataclass
class SearchResponse:
    query: ParsedQuery
    results: list[Scored]
    elapsed_ms: float
    relaxed_filters: list[str]  # filters dropped because nothing matched them
    timings: dict[str, float] = field(default_factory=dict)  # ms per stage
    hidden: list[Scored] = field(default_factory=list)  # below the relevance gate, best first


@dataclass
class IndexReport:
    indexed: int
    excluded: int  # matched a privacy exclusion, not stored
    empty: int     # no searchable text, not stored


def is_excluded(item: Item, patterns: list[str]) -> bool:
    """A pattern excludes an item when it matches its URL, file path or title.

    Plain words match anywhere (case-insensitive); patterns containing * or ?
    are glob patterns, e.g. "*bank*" or "*.medical.example.com*".
    """
    haystacks = [item.original_reference.lower(), item.title.lower()]
    for raw in patterns:
        p = raw.strip().lower()
        if not p:
            continue
        if any(ch in p for ch in "*?["):
            if any(fnmatch.fnmatch(h, p) for h in haystacks):
                return True
        elif any(p in h for h in haystacks):
            return True
    return False


def _when(item: Item) -> datetime | None:
    try:
        return item.dt
    except (ValueError, TypeError):
        return None


_AUTO = object()


def image_score(similarity: float) -> float:
    """CLIP similarity mapped to 0..1 on the scale of the other signals."""
    span = IMAGE_FULL_SIMILARITY - IMAGE_MIN_SIMILARITY
    return max(0.0, min(1.0, (similarity - IMAGE_MIN_SIMILARITY) / span))


def passage(item: Item, keywords: list[str], limit: int = 240) -> str:
    """What the reranker reads: title, labels and the part of the text where
    a query word appears (the start of the text when none does)."""
    head = " · ".join(p for p in (item.title, item.description, ", ".join(item.tags)) if p)
    text = " ".join(item.content.split())
    lower = text.lower()
    hits = [lower.find(k.lower()) for k in keywords if k and k.lower() in lower]
    start = max(0, min(hits) - limit // 4) if hits else 0
    return f"{head}\n{text[start:start + limit]}".strip()


class SearchEngine:
    def __init__(self, data_dir: str | Path | None = "data", prefer_chroma: bool = False,
                 image_model=_AUTO, reranker=_AUTO, background_backfill: bool = True):
        """``data_dir=None`` keeps everything in memory (tests, demos).

        ``image_model`` and ``reranker`` default to the local models when
        installed (None turns them off; tests pass fakes)."""
        self.data_dir = Path(data_dir) if data_dir else None
        self._lock = threading.RLock()
        self.db = Database(self.data_dir / "findthat.db" if self.data_dir else ":memory:")
        self.embedder = get_embedder()
        self.vectors = open_vector_store(
            self.data_dir / "vectors" if self.data_dir else None,
            self.embedder.name,
            prefer_chroma=prefer_chroma,
        )
        self._query_cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._image_query_cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self.images = get_image_model() if image_model is _AUTO else image_model
        self.image_vectors = (NumpyVectorStore(self.data_dir / "vectors" if self.data_dir else None,
                                               f"image_{self.images.name}")
                              if self.images else None)
        self.reranker = get_reranker() if reranker is _AUTO else reranker
        # Search stages; scripts/bench.py turns them off one by one to measure each.
        self.stages = {"keyword": True, "entities": True, "image": True, "rerank": True,
                       "gate": True}
        self._sync_vectors()
        self._backfill_thread: threading.Thread | None = None
        if self.images:
            if background_backfill:
                self._backfill_thread = threading.Thread(target=self.backfill_images, daemon=True,
                                                         name="findthat-image-backfill")
                self._backfill_thread.start()
            else:
                self.backfill_images()

    # --- privacy settings ------------------------------------------------
    @property
    def exclusions(self) -> list[str]:
        return self.db.get_setting("exclusions", [])

    def set_exclusions(self, patterns: list[str]) -> int:
        """Save exclusion patterns and drop already-indexed items they match."""
        with self._lock:
            self.db.set_setting("exclusions", patterns)
            drop = [it.id for it in self.db.all() if is_excluded(it, patterns)]
            self.remove(drop)
            return len(drop)

    # --- indexing (the unified pipeline every source goes through) ---------
    def _sync_vectors(self) -> None:
        """Rebuild the vectors if they no longer match the items (a crash
        between the two writes, a deleted vectors folder, a new model)."""
        if self.vectors.count() != self.db.count():
            self.vectors.clear()  # also drops vectors of items no longer stored
            self._embed(self.db.all())

    def backfill_images(self) -> int:
        """Give screenshots indexed before the image model (or without it) their
        image vector and labels. Runs in small batches so searches can go on."""
        if not self.images:
            return 0
        done = 0
        todo = [it.id for it in self.db.all()
                if it.source_type == "screenshot" and it.id not in self.image_vectors._row
                and is_image(it.original_reference)]
        for start in range(0, len(todo), BACKFILL_BATCH):
            batch = [i for i in self.db.get_many(todo[start:start + BACKFILL_BATCH]).values()]
            done += self.index(batch).indexed
        return done

    def _see_images(self, items: list[Item]) -> list[Item]:
        """Image vectors and labels for screenshots and photos (local CLIP).
        Returns the items with the labels added to their tags."""
        shots = [n for n, it in enumerate(items)
                 if it.source_type == "screenshot" and is_image(it.original_reference)]
        if not self.images or not shots:
            return items
        try:
            vecs = self.images.encode_images([items[n].original_reference for n in shots])
        except Exception as exc:  # one unreadable image: do them one by one
            log.warning("Image batch failed (%s); retrying one by one", exc)
            vecs = []
            for n in shots:
                try:
                    vecs.append(self.images.encode_images([items[n].original_reference])[0])
                except Exception:
                    vecs.append(None)
        out = list(items)
        ids, keep = [], []
        for n, vec in zip(shots, vecs):
            if vec is None:
                continue
            item = out[n]
            labels = [lb for lb in self.images.labels(vec) if lb not in item.tags]
            out[n] = replace(item, tags=[*item.tags, *labels])
            ids.append(item.id)
            keep.append(vec)
        if ids:
            self.image_vectors.add(ids, np.asarray(keep), ["screenshot"] * len(ids))
        return out

    def _embed(self, items: list[Item]) -> None:
        if not items:
            return
        vecs = self.embedder.encode([it.search_text() for it in items])
        self.vectors.add([it.id for it in items], vecs, [it.source_type for it in items])

    def index(self, items: list[Item]) -> IndexReport:
        """Normalise, de-duplicate, store and embed items from any source.

        Items whose id is already indexed are updated, not duplicated; within
        one batch the last item with an id wins.
        """
        with self._lock:
            patterns = self.exclusions
            batch: dict[str, Item] = {}
            excluded = empty = 0
            for it in items:
                if is_excluded(it, patterns):
                    excluded += 1
                elif not it.search_text().strip():
                    empty += 1
                else:
                    batch[it.id] = it
            keep = self._see_images(list(batch.values()))
            self.db.upsert(keep, {it.id: entity_extractor.extract(it) for it in keep})
            self._embed(keep)
            return IndexReport(len(keep), excluded, empty)

    def remove(self, ids: list[str]) -> int:
        with self._lock:
            ids = list(ids)
            self.vectors.delete(ids)
            if self.image_vectors:
                self.image_vectors.delete(ids)
            return self.db.delete(ids)

    def remove_with_related(self, item_id: str) -> int:
        """Remove an item; for a document chunk, remove the whole document."""
        with self._lock:
            return self.remove(self.db.related_ids(item_id))

    def clear(self) -> None:
        with self._lock:
            self.db.clear()
            self.vectors.clear()
            if self.image_vectors:
                self.image_vectors.clear()
            self._query_cache.clear()
            self._image_query_cache.clear()

    def counts(self) -> dict[str, int]:
        return self.db.counts()

    def query_vector(self, text: str) -> np.ndarray:
        """Embedding of a query, cached: repeated and refined searches skip the model."""
        key = " ".join(text.lower().split())
        with self._lock:
            hit = self._query_cache.get(key)
            if hit is not None:
                self._query_cache.move_to_end(key)
                return hit
            vector = self.embedder.encode([key])[0]
            self._query_cache[key] = vector
            if len(self._query_cache) > QUERY_CACHE_SIZE:
                self._query_cache.popitem(last=False)
            return vector

    def image_query_vector(self, text: str) -> np.ndarray:
        """CLIP text vector of a query, cached like `query_vector`."""
        key = " ".join(text.lower().split())
        with self._lock:
            hit = self._image_query_cache.get(key)
            if hit is not None:
                self._image_query_cache.move_to_end(key)
                return hit
            vector = self.images.encode_text([key])[0]
            self._image_query_cache[key] = vector
            if len(self._image_query_cache) > QUERY_CACHE_SIZE:
                self._image_query_cache.popitem(last=False)
            return vector

    def linked_items(self, text: str, source_type: str | None = None) -> dict[str, list[str]]:
        """Items linked to entities the query names: id -> entity labels."""
        known = self.db.entities_named(entity_extractor.query_candidates(text))
        if not known:
            return {}
        return self.db.entity_items(known, source_type, ENTITY_CANDIDATES)

    # --- search ----------------------------------------------------------
    def quick_search(self, text: str, source_filter: str | None = None,
                     limit: int = 5, now: datetime | None = None) -> list[Item]:
        """Keyword matches only (FTS5 bm25 order, no model, no scoring): shown
        while `search` ranks the full list."""
        q = parse_query(text, now=now or datetime.now())
        source = source_filter or q.source_type
        if not q.keywords:
            return []
        with self._lock:
            ids = self.db.keyword_candidates(q.keywords, source, limit * 4)
            items = self.db.get_many(ids)
        out: list[Item] = []
        seen: set[str] = set()
        for i in ids:
            item = items.get(i)
            if item is None or (item.parent_id or item.id) in seen:
                continue
            seen.add(item.parent_id or item.id)
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def related(self, item_id: str, limit: int = 3) -> list[Item]:
        """Other items that share entities with this one (same company, site,
        topic...), then the closest in meaning. Never the same document."""
        with self._lock:
            item = self.db.get(item_id)
            if item is None:
                return []
            own = item.parent_id or item.id
            extension = Path(item.title).suffix.lstrip(".").lower()
            labels = [  # too common to relate two items: one-word name pieces, file types
                label for label, kind in entity_extractor.extract(item)
                if not (kind == "name" and " " not in label) and label.lower() != extension
            ]
            known = self.db.entities_named(labels)
            linked = self.db.entity_items(known, None, ENTITY_CANDIDATES) if known else {}
            ranked = sorted(linked, key=lambda i: len(linked[i]), reverse=True)
            vector = self.vectors.vector(item_id)
            if vector is not None:
                near = self.vectors.query(vector, limit * 4 + 1)
                ranked += [i for i, sim in near.items()
                           if i not in linked and sim >= RELATED_MIN_SIMILARITY]
            items = self.db.get_many(ranked)
        out: list[Item] = []
        seen = {own}
        for i in ranked:
            other = items.get(i)
            if other is None or (other.parent_id or other.id) in seen:
                continue
            seen.add(other.parent_id or other.id)
            out.append(other)
            if len(out) >= limit:
                break
        return out

    def search(self, text: str, source_filter: str | None = None, limit: int = 10,
               now: datetime | None = None) -> SearchResponse:
        """Hybrid retrieval: four retrievers, rank fusion, a cross-encoder
        rerank and a relevance gate. See the README section "Search"."""
        started = time.perf_counter()
        timings: dict[str, float] = {}
        clock = [started]

        def lap(stage: str) -> None:
            now_t = time.perf_counter()
            timings[stage] = round((now_t - clock[0]) * 1000, 2)
            clock[0] = now_t

        now = now or datetime.now()
        q = parse_query(text, now=now)
        if source_filter:  # the source chips in the UI are explicit filters
            q.source_type = source_filter
        lap("parse")

        with self._lock:
            total = self.db.count()
            if not total or not text.strip():
                return SearchResponse(q, [], 0.0, [], timings)
            qvec = self.query_vector(q.semantic_query)
            semantic = self.vectors.query(qvec, SEMANTIC_CANDIDATES, q.source_type)
            lap("semantic")
            keyword_ids: list[str] = []
            if self.stages["keyword"]:
                keyword_ids = self.db.keyword_candidates(q.keywords, q.source_type, KEYWORD_CANDIDATES)
                if q.date_start and q.date_end:  # the remembered window first, so the cap can't cut it
                    window = self.db.keyword_candidates(
                        q.keywords, q.source_type, KEYWORD_CANDIDATES,
                        since=(q.date_start - DATE_GRACE).isoformat(timespec="seconds"),
                        until=(q.date_end + DATE_GRACE).isoformat(timespec="seconds"))
                    keyword_ids = list(dict.fromkeys([*window, *keyword_ids]))
            lap("keyword")
            linked = self.linked_items(q.semantic_query, q.source_type) if self.stages["entities"] else {}
            lap("entities")
            pictures: dict[str, float] = {}
            if (self.stages["image"] and self.images and self.image_vectors.count()
                    and _about_pictures(q)):
                ivec = self.image_query_vector(q.raw)
                pictures = {i: sim for i, sim in
                            self.image_vectors.query(ivec, IMAGE_CANDIDATES).items()
                            if sim >= IMAGE_MIN_SIMILARITY}
            lap("image")

        # Only candidates are loaded and scored, never every item.
        candidate_ids = list(dict.fromkeys([*semantic, *keyword_ids, *linked, *pictures]))
        items = self.db.get_many(candidate_ids)
        docs = {i: Doc.of(items[i]) for i in candidate_ids if i in items}
        idf = {kw: math.log(1 + total / (1 + self.db.keyword_doc_count(kw))) for kw in q.keywords}
        candidate_ids = [i for i in candidate_ids if i in docs]
        # Found only by the keyword index, which is a superset: kept below only
        # if a keyword really matches.
        keyword_only = {i for i in keyword_ids
                        if i not in semantic and i not in linked and i not in pictures}

        relaxed: list[str] = []
        candidates = [docs[i] for i in candidate_ids]
        if q.source_type:
            candidates = [d for d in candidates if d.item.source_type == q.source_type]
        if q.date_start and q.date_end:
            lo, hi = q.date_start - DATE_GRACE, q.date_end + DATE_GRACE
            in_range = [d for d in candidates if (w := _when(d.item)) and lo <= w <= hi]
            if in_range:
                candidates = in_range
            else:
                relaxed.append("date")  # nothing in that window: rank by date instead

        missing = [d.item.id for d in candidates if d.item.id not in semantic]
        if missing:  # keyword- or link-only candidates: use their stored vectors
            semantic.update(self.vectors.similarities(missing, qvec))
            still = [docs[i] for i in missing if i not in semantic]
            if still:  # no stored vector (should not happen): embed them
                vecs = self.embedder.encode([d.item.search_text() for d in still])
                for d, v in zip(still, vecs):
                    semantic[d.item.id] = float(v @ qvec)

        scored: list[Scored] = []
        for d in candidates:
            sim = semantic.get(d.item.id, 0.0)
            picture = image_score(pictures.get(d.item.id, 0.0))
            s = score_item(d, max(sim, picture), q, idf, now)
            s.parts["image"] = picture
            scored.append(s)
        scored = [s for s in scored if s.item.id not in keyword_only or s.parts["keyword"] > 0]
        for s in scored:  # name the entity links and image matches behind a result
            said = " ".join(s.reasons[:1]).lower()
            labels = [label for label in linked.get(s.item.id, []) if label.lower() not in said]
            if labels:
                s.reasons.insert(1, "Linked by " + ", ".join(labels[:4]))
            if s.parts["image"] >= IMAGE_CLEAR_MATCH:
                seen = [t for t in s.item.tags if t.lower() in q.raw.lower()]
                s.reasons.insert(0, "Picture shows " + ", ".join(seen[:3]) if seen
                                 else "The picture matches your description")
                if s.reasons[-1] == "Loosely related to your description":
                    s.reasons.pop()
        lap("score")

        # Reciprocal Rank Fusion over the four retrievers picks what the
        # reranker reads; the order inside each list is its own score.
        alive = {s.item.id for s in scored}
        lists = [[i for i in semantic if i in alive], [i for i in keyword_ids if i in alive],
                 [i for i in linked if i in alive], [i for i in pictures if i in alive],
                 [s.item.id for s in sorted(scored, key=lambda s: s.score, reverse=True)]]
        fused = rrf(lists)
        scored.sort(key=lambda s: fused.get(s.item.id, 0.0), reverse=True)
        lap("fusion")

        pool = _one_per_document(scored, RERANK_POOL)
        if self.reranker and self.stages["rerank"] and pool:
            relevance = self.reranker.scores(q.raw, [passage(s.item, q.keywords) for s in pool])
            for s, r in zip(pool, relevance):
                # A cross-encoder reads text; for a photo the picture match speaks instead.
                if s.parts.get("image", 0.0) >= IMAGE_CLEAR_MATCH:
                    r = max(r, s.parts["image"])
                s.parts["rerank"] = r
                s.parts["first_stage"] = s.score
                s.score = RERANK_WEIGHT * r + (1 - RERANK_WEIGHT) * s.score
        lap("rerank")
        pool.sort(key=lambda s: s.score, reverse=True)

        shown, hidden = [], []
        for s in pool:
            (shown if not self.stages["gate"] or _relevant(s) else hidden).append(s)
        elapsed = (time.perf_counter() - started) * 1000
        timings["total"] = round(elapsed, 2)
        return SearchResponse(q, shown[:limit], elapsed, relaxed, timings, hidden[:3])


PICTURE_WORDS = {"image", "images", "photo", "photos", "picture", "pictures", "pic", "pics",
                 "screenshot", "screenshots", "selfie", "drawing", "diagram", "meme", "looks",
                 "showing", "shows"}


def _about_pictures(q) -> bool:
    """Whether to ask the image model (22 ms per query). Photo labels are
    already tags, so plain text search finds most pictures; the image
    retriever is for queries that describe what a picture looks like."""
    if q.source_type not in (None, "screenshot"):
        return False
    words = set(q.raw.lower().replace(",", " ").split())
    return q.source_type == "screenshot" or bool(q.visual_attributes) or bool(words & PICTURE_WORDS)


def _one_per_document(scored: list[Scored], limit: int) -> list[Scored]:
    """The first (best) chunk of each document, in order."""
    seen: set[str] = set()
    out: list[Scored] = []
    for s in scored:
        key = s.item.parent_id or s.item.id
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def _relevant(s: Scored) -> bool:
    """Shown only when some signal says it really matches: the reranker, most
    of the keywords, or the picture; otherwise it is padding."""
    first = s.parts.get("first_stage", s.score)
    return (first >= GATE_FIRST_STAGE or s.parts.get("rerank", 0.0) >= GATE_RERANK
            or s.parts["keyword"] >= 0.5 or s.parts.get("image", 0.0) >= IMAGE_CLEAR_MATCH)


def main(argv: list[str]) -> int:
    """Try search before the app exists:

        python -m search.retrieval --import demo_data/*.json
        python -m search.retrieval "hackathon prize I saw last week"
    """
    import argparse
    import sys

    from ingestion.chrome_import import UnrecognisedExport, parse_chrome_file

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="python -m search.retrieval")
    parser.add_argument("query", nargs="*", help="what you remember")
    parser.add_argument("--import", dest="files", nargs="+", default=[],
                        help="Chrome export files to index first")
    parser.add_argument("--data", default="data", help="index folder (default: data)")
    args = parser.parse_args(argv)
    if not args.query and not args.files:
        parser.print_help()
        return 1

    engine = SearchEngine(args.data)
    status = 0
    for path in args.files:
        try:
            report = engine.index(parse_chrome_file(Path(path).read_bytes()))
            print(f"{path}: indexed {report.indexed}, excluded {report.excluded}")
        except (OSError, UnrecognisedExport) as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            status = 1
    if args.query:
        response = engine.search(" ".join(args.query))
        print(f"{len(response.results)} results in {response.elapsed_ms:.0f} ms")
        for hit in response.results:
            print(f"  {hit.score:.2f}  [{hit.item.source_type}] {hit.item.title}")
            print(f"        {hit.item.original_reference}")
            print(f"        why: {'; '.join(hit.reasons)}")
    return status


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))
