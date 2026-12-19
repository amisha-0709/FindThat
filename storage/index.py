"""The search index: SQLite for items, a vector store for meaning.

Everything that adds to or takes from the index goes through `Index`, so the
two stores never drift apart:

    from storage.index import Index

    index = Index("data")                 # Index(None) keeps it in memory
    index.upsert(items)                   # list[Item] from any ingestion module
    index.delete(ids)                     # by item id
    index.remove(item_id)                 # "remove from index" button: the whole document
    index.clear()                         # "clear the entire index"
    index.add_exclusion("bank.example")   # never index a site, folder or file again
    index.semantic("purple project site", k=20)   # -> {item_id: similarity}
    index.db.keyword(["langgraph"])               # -> {item_id: bm25 score}
    index.db.entity_items(["python"])             # -> {item_id: [labels]}

Hybrid ranking over all three lives in search/hybrid.py.

It plugs straight into the background watcher:

    Watcher(folders, on_index=index.upsert, on_remove=index.delete)

SQLite is the source of truth. Vectors are written first and rows second, so a
crash in between leaves at most a stray vector, which `reconcile()` (run on
open) removes; items whose vectors are missing are embedded again.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Iterable

import numpy as np

from storage import entities as entity_extractor
from storage import thumbnails
from storage.database import Database
from storage.models import SOURCE_TYPES, Item
from storage.vector_store import open_vector_store

log = logging.getLogger(__name__)

EXCLUSIONS_KEY = "exclusions"
EMBED_BATCH = 256
QUERY_CACHE_SIZE = 256


class Index:
    def __init__(self, data_dir: str | Path | None = "data", embedder=None,
                 prefer_chroma: bool = False, reconcile: bool = True,
                 make_thumbnails: bool = True):
        if embedder is None:
            from search.embeddings import get_embedder
            embedder = get_embedder()
        self.embedder = embedder
        self.data_dir = Path(data_dir) if data_dir else None
        self.db = Database(self.data_dir / "findthat.db" if self.data_dir else ":memory:")
        self.vectors = open_vector_store(self.data_dir, embedder.name, prefer_chroma)
        self._lock = threading.RLock()
        self._query_cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self.thumbs_dir = self.data_dir / ".thumbs" if self.data_dir and make_thumbnails else None
        if reconcile:
            self.reconcile()

    @property
    def backend(self) -> str:
        return self.vectors.backend

    # --- writing -----------------------------------------------------------

    def upsert(self, items: Iterable[Item]) -> int:
        """Add or update items; returns how many were stored.

        Items matching an exclusion are dropped. When a batch carries chunks of
        a document (same parent_id), chunks of that document that are not in
        the batch are removed, so a re-indexed file that got shorter leaves no
        old text behind. Ingestion modules always send a document whole.
        """
        exclusions = self.exclusions()
        batch: dict[str, Item] = {}
        for item in items:
            if item.source_type not in SOURCE_TYPES:
                raise ValueError(f"unknown source_type {item.source_type!r}")
            if not _excluded(item, exclusions):
                batch[item.id] = item  # last copy of an id wins
        if not batch:
            return 0
        kept = list(batch.values())

        with self._lock:
            stored = self.db.ids_for_parents(it.parent_id for it in kept)
            stale = sorted(set().union(*stored.values()) - batch.keys()) if stored else []
            vectors = self._embed([it.search_text() for it in kept])
            self.vectors.add([it.id for it in kept], vectors, [it.source_type for it in kept])
            self.db.upsert(kept, {it.id: entity_extractor.extract(it) for it in kept})
            if stale:
                self._delete(stale)
        if self.thumbs_dir:
            for it in kept:  # outside the lock: image work must not block searches
                thumbnails.make(it, self.thumbs_dir)
        return len(kept)

    def delete(self, ids: Iterable[str]) -> int:
        """Remove items by id; returns how many rows were removed."""
        with self._lock:
            return self._delete(list(dict.fromkeys(ids)))

    def _delete(self, ids: list[str]) -> int:
        if not ids:
            return 0
        removed = self.db.delete(ids)
        self.vectors.delete(ids)
        if self.thumbs_dir:
            for item_id in ids:
                thumbnails.remove(item_id, self.thumbs_dir)
        return removed

    def remove(self, item_id: str) -> list[str]:
        """Remove a result from the index: the item and every chunk of its document."""
        with self._lock:
            ids = self.db.related_ids(item_id)
            self._delete(ids)
            return ids

    def clear(self) -> None:
        """Delete every indexed item. Exclusions are kept."""
        with self._lock:
            self.db.clear()
            self.vectors.clear()
            self._query_cache.clear()
            if self.thumbs_dir:
                thumbnails.remove_all(self.thumbs_dir)

    # --- privacy: exclusions -------------------------------------------------

    def exclusions(self) -> list[str]:
        return list(self.db.get_setting(EXCLUSIONS_KEY, []))

    def add_exclusion(self, pattern: str) -> int:
        """Never index items whose address or path contains `pattern`, and
        remove those already indexed. Returns how many items were removed.

        e.g. "bank.example" for a website, "/Documents/Medical" for a folder.
        """
        pattern = pattern.strip()
        if not pattern:
            raise ValueError("an exclusion can't be empty")
        with self._lock:
            current = self.exclusions()
            if pattern.lower() not in (p.lower() for p in current):
                self.db.set_setting(EXCLUSIONS_KEY, current + [pattern])
            return self._delete(self.db.ids_matching_reference(pattern))

    def remove_exclusion(self, pattern: str) -> None:
        """Allow indexing again. Items removed earlier come back on their next import."""
        with self._lock:
            keep = [p for p in self.exclusions() if p.lower() != pattern.strip().lower()]
            self.db.set_setting(EXCLUSIONS_KEY, keep)

    # --- reading -------------------------------------------------------------

    def get(self, item_id: str) -> Item | None:
        return self.db.get(item_id)

    def get_many(self, ids: Iterable[str]) -> dict[str, Item]:
        return self.db.get_many(ids)

    def all(self, source_type: str | None = None) -> list[Item]:
        return self.db.all(source_type)

    def counts(self) -> dict[str, int]:
        """Items per source for the home screen; a document counts once."""
        return self.db.counts()

    def __len__(self) -> int:
        return self.db.count()

    def thumbnail(self, item_id: str) -> Path | None:
        """Small preview image of a screenshot, if one was made."""
        return thumbnails.path_for(item_id, self.thumbs_dir) if self.thumbs_dir else None

    def query_vector(self, query: str) -> np.ndarray:
        """Embedding of a query, cached: repeated and refined searches skip the model."""
        key = " ".join(query.lower().split())
        with self._lock:
            hit = self._query_cache.get(key)
            if hit is not None:
                self._query_cache.move_to_end(key)
                return hit
        vector = self._embed([key])[0]
        with self._lock:
            self._query_cache[key] = vector
            if len(self._query_cache) > QUERY_CACHE_SIZE:
                self._query_cache.popitem(last=False)
        return vector

    def semantic(self, query: str, k: int = 50, source_type: str | None = None, *,
                 source_types: list[str] | None = None,
                 allowed: set[str] | None = None) -> dict[str, float]:
        """Ids of the k items closest in meaning to `query`, with similarity
        (higher is closer), best first. `source_types` and `allowed` (ids)
        restrict the candidates. Hybrid ranking is built on this in search/."""
        if not query.strip():
            return {}
        if source_type:
            source_types = [source_type]
        hits = self.vectors.query(self.query_vector(query), k, source_types, allowed)
        if not hits:
            return {}
        known = self.db.get_many(hits).keys()  # skip a stray vector with no row
        return {i: s for i, s in hits.items() if i in known}

    # --- upkeep --------------------------------------------------------------

    def reconcile(self) -> tuple[int, int]:
        """Make the vector store match SQLite. Returns (embedded, removed)."""
        with self._lock:
            rows = self.db.all_ids()
            vecs = self.vectors.ids()
            orphans = sorted(vecs - rows)
            if orphans:
                self.vectors.delete(orphans)
            missing = sorted(rows - vecs)
            if missing:
                items = list(self.db.get_many(missing).values())
                self.vectors.add([it.id for it in items],
                                 self._embed([it.search_text() for it in items]),
                                 [it.source_type for it in items])
            if orphans or missing:
                log.info("Index reconciled: %d embedded, %d stray vectors removed",
                         len(missing), len(orphans))
            return len(missing), len(orphans)

    def _embed(self, texts: list[str]) -> np.ndarray:
        parts = [self.embedder.encode(texts[i:i + EMBED_BATCH])
                 for i in range(0, len(texts), EMBED_BATCH)]
        return np.vstack(parts) if parts else np.zeros((0, 0), dtype=np.float32)


def _excluded(item: Item, exclusions: list[str]) -> bool:
    ref = (item.original_reference or "").lower()
    return any(p.lower() in ref for p in exclusions if p)
