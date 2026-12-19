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
"""

from __future__ import annotations

import fnmatch
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from search.embeddings import get_embedder
from search.query_parser import ParsedQuery, parse_query
from search.ranking import Doc, Scored, idf_table, keyword_score, score_item
from storage.database import Database
from storage.models import Item
from storage.vector_store import open_vector_store

SEMANTIC_CANDIDATES = 200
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
    def __init__(self, data_dir: str | Path | None = "data", prefer_chroma: bool = True):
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
            self.db.upsert(keep)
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

    def counts(self) -> dict[str, int]:
        return self.db.counts()

    # --- search ----------------------------------------------------------
    def search(self, text: str, source_filter: str | None = None, limit: int = 10,
               now: datetime | None = None) -> SearchResponse:
        started = time.perf_counter()
        now = now or datetime.now()
        q = parse_query(text, now=now)
        if source_filter:  # the source chips in the UI are explicit filters
            q.source_type = source_filter

        with self._lock:
            all_items = self.db.all()
            if not all_items or not text.strip():
                return SearchResponse(q, [], 0.0, [])
            qvec = self.embedder.encode([q.semantic_query])[0]
            semantic = self.vectors.query(qvec, SEMANTIC_CANDIDATES, q.source_type)

        docs = {it.id: Doc.of(it) for it in all_items}
        idf = idf_table(list(docs.values()), q.keywords)

        # Candidates: semantic neighbours plus anything with a keyword hit.
        candidate_ids = {i for i in semantic if i in docs}
        if q.keywords:
            candidate_ids |= {i for i, d in docs.items() if keyword_score(d, q.keywords, idf)[0] > 0}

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

        missing = [d for d in candidates if d.item.id not in semantic]
        if missing:  # keyword-only candidates still need a semantic score
            vecs = self.embedder.encode([d.item.search_text() for d in missing])
            for d, v in zip(missing, vecs):
                semantic[d.item.id] = float(v @ qvec)

        scored = [score_item(d, semantic.get(d.item.id, 0.0), q, idf, now) for d in candidates]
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
