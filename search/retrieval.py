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
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from search.embeddings import get_embedder
from search.query_parser import ParsedQuery, parse_query
import math

import numpy as np

from search.ranking import Doc, Scored, score_item
from storage import entities as entity_extractor
from storage.database import Database
from storage.models import Item
from storage.vector_store import open_vector_store

SEMANTIC_CANDIDATES = 200
KEYWORD_CANDIDATES = 500   # best BM25 matches considered for keyword scoring
ENTITY_CANDIDATES = 100
QUERY_CACHE_SIZE = 256
RELATED_MIN_SIMILARITY = 0.5  # "Related" by meaning only when clearly close
DATE_GRACE = timedelta(days=1)


@dataclass
class SearchResponse:
    query: ParsedQuery
    results: list[Scored]
    elapsed_ms: float
    relaxed_filters: list[str]  # filters dropped because nothing matched them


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


class SearchEngine:
    def __init__(self, data_dir: str | Path | None = "data", prefer_chroma: bool = False):
        """``data_dir=None`` keeps everything in memory (tests, demos)."""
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
        self._sync_vectors()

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
            keep = list(batch.values())
            self.db.upsert(keep, {it.id: entity_extractor.extract(it) for it in keep})
            self._embed(keep)
            return IndexReport(len(keep), excluded, empty)

    def remove(self, ids: list[str]) -> int:
        with self._lock:
            ids = list(ids)
            self.vectors.delete(ids)
            return self.db.delete(ids)

    def remove_with_related(self, item_id: str) -> int:
        """Remove an item; for a document chunk, remove the whole document."""
        with self._lock:
            return self.remove(self.db.related_ids(item_id))

    def clear(self) -> None:
        with self._lock:
            self.db.clear()
            self.vectors.clear()
            self._query_cache.clear()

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
        started = time.perf_counter()
        now = now or datetime.now()
        q = parse_query(text, now=now)
        if source_filter:  # the source chips in the UI are explicit filters
            q.source_type = source_filter

        with self._lock:
            total = self.db.count()
            if not total or not text.strip():
                return SearchResponse(q, [], 0.0, [])
            qvec = self.query_vector(q.semantic_query)
            semantic = self.vectors.query(qvec, SEMANTIC_CANDIDATES, q.source_type)
            keyword_ids = self.db.keyword_candidates(q.keywords, q.source_type, KEYWORD_CANDIDATES)
            if q.date_start and q.date_end:  # the remembered window first, so the cap can't cut it
                window = self.db.keyword_candidates(
                    q.keywords, q.source_type, KEYWORD_CANDIDATES,
                    since=(q.date_start - DATE_GRACE).isoformat(timespec="seconds"),
                    until=(q.date_end + DATE_GRACE).isoformat(timespec="seconds"))
                keyword_ids = list(dict.fromkeys([*window, *keyword_ids]))
            linked = self.linked_items(q.semantic_query, q.source_type)

        # Only candidates are loaded and scored, never every item.
        candidate_ids = list(dict.fromkeys([*semantic, *keyword_ids, *linked]))
        items = self.db.get_many(candidate_ids)
        docs = {i: Doc.of(items[i]) for i in candidate_ids if i in items}
        idf = {kw: math.log(1 + total / (1 + self.db.keyword_doc_count(kw))) for kw in q.keywords}
        candidate_ids = [i for i in candidate_ids if i in docs]
        # Found only by the keyword index, which is a superset: kept below only
        # if a keyword really matches.
        keyword_only = {i for i in keyword_ids if i not in semantic and i not in linked}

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

        scored = [score_item(d, semantic.get(d.item.id, 0.0), q, idf, now) for d in candidates]
        scored = [s for s in scored if s.item.id not in keyword_only or s.parts["keyword"] > 0]
        for s in scored:  # name the entity links behind a result, unless "Mentions" already does
            said = " ".join(s.reasons[:1]).lower()
            labels = [label for label in linked.get(s.item.id, []) if label.lower() not in said]
            if labels:
                s.reasons.insert(1, "Linked by " + ", ".join(labels[:4]))
        scored.sort(key=lambda s: s.score, reverse=True)

        # One result per document: keep its best-matching chunk.
        seen_parents: set[str] = set()
        results: list[Scored] = []
        for s in scored:
            key = s.item.parent_id or s.item.id
            if key in seen_parents:
                continue
            seen_parents.add(key)
            results.append(s)
            if len(results) >= limit:
                break
        elapsed = (time.perf_counter() - started) * 1000
        return SearchResponse(q, results, elapsed, relaxed)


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
