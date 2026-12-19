"""Vector storage for semantic search.

The default is a NumPy store: exact search over vectors held in memory and
saved to disk. At FindThat's scale (up to ~100k items) that is faster than an
approximate index. ChromaDB is kept as an option (`prefer_chroma=True`).
Both store vectors FindThat computes itself (see search/embeddings.py), so the
embedding model stays under our control, and ChromaDB never downloads its own.

Each embedding model gets its own collection: vectors from different models
(or sizes) never mix, and switching models simply builds a fresh collection.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


class NumpyVectorStore:
    """Exact search over a float32 matrix held in memory.

    Up to roughly 100k items, one matrix-vector product is a few milliseconds:
    faster than an approximate index and never misses a match. Rows grow in
    place (capacity doubles) and deletes swap in the last row, so adding or
    removing one file never copies the whole matrix.
    """

    backend = "numpy"

    def __init__(self, path: str | Path | None, namespace: str):
        self.file = Path(path) / f"vectors_{namespace}.npz" if path else None
        self._ids: list[str] = []
        self._row: dict[str, int] = {}
        self._sources: list[str] = []
        self._source_arr: np.ndarray | None = None  # cache for source filters
        self._buf = np.zeros((0, 0), dtype=np.float32)
        if self.file and self.file.exists():
            try:
                data = np.load(self.file, allow_pickle=False)
                self._ids = [str(i) for i in data["ids"]]
                self._sources = [str(s) for s in data["sources"]]
                self._buf = np.ascontiguousarray(data["matrix"], dtype=np.float32)
                if len(self._buf) != len(self._ids):
                    raise ValueError("ids and vectors differ in length")
                self._row = {i: n for n, i in enumerate(self._ids)}
            except (OSError, ValueError, KeyError) as exc:
                # A damaged file is rebuilt by Index.reconcile() from SQLite.
                log.warning("Ignoring unreadable vector file %s (%s)", self.file, exc)
                self._ids, self._sources, self._row = [], [], {}
                self._buf = np.zeros((0, 0), dtype=np.float32)

    @property
    def matrix(self) -> np.ndarray:
        return self._buf[:len(self._ids)]

    def _save(self) -> None:
        if not self.file:
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name(self.file.stem + ".tmp.npz")
        np.savez(tmp, ids=np.array(self._ids, dtype=str),
                 sources=np.array(self._sources, dtype=str), matrix=self.matrix)
        tmp.replace(self.file)

    def add(self, ids: list[str], vectors: np.ndarray, sources: list[str]) -> None:
        if not ids:
            return
        vectors = np.asarray(vectors, dtype=np.float32)
        if self._buf.shape[1:] != vectors.shape[1:]:
            if self._ids:
                raise ValueError("vector size differs from the stored vectors")
            self._buf = np.zeros((0, vectors.shape[1]), dtype=np.float32)
        for item_id, vector, source in zip(ids, vectors, sources):
            row = self._row.get(item_id)
            if row is None:
                row = len(self._ids)
                if row >= len(self._buf):
                    grown = np.zeros((max(64, 2 * len(self._buf)), vectors.shape[1]), dtype=np.float32)
                    grown[:row] = self._buf[:row]
                    self._buf = grown
                self._ids.append(item_id)
                self._sources.append(source)
                self._row[item_id] = row
            else:
                self._sources[row] = source
            self._buf[row] = vector
        self._source_arr = None
        self._save()

    def query(self, vector: np.ndarray, k: int, source_types: list[str] | None = None,
              allowed: set[str] | None = None) -> dict[str, float]:
        """Top k ids by cosine similarity, best first, optionally only among
        `source_types` and/or the ids in `allowed`."""
        n = len(self._ids)
        if not n or k <= 0:
            return {}
        sims = self.matrix @ np.asarray(vector, dtype=np.float32)
        if source_types or allowed is not None:
            mask = np.ones(n, dtype=bool)
            if source_types:
                if self._source_arr is None:
                    self._source_arr = np.array(self._sources)
                mask &= np.isin(self._source_arr, list(source_types))
            if allowed is not None:
                keep = np.zeros(n, dtype=bool)
                rows = [self._row[i] for i in allowed if i in self._row]
                keep[rows] = True
                mask &= keep
            sims = np.where(mask, sims, -np.inf)
        k = min(k, n)
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        return {self._ids[i]: float(sims[i]) for i in top if np.isfinite(sims[i])}

    def _drop(self, ids: list[str]) -> bool:
        dropped = False
        for item_id in ids:
            row = self._row.pop(item_id, None)
            if row is None:
                continue
            last = len(self._ids) - 1
            if row != last:  # move the last row into the gap
                moved = self._ids[last]
                self._ids[row] = moved
                self._sources[row] = self._sources[last]
                self._buf[row] = self._buf[last]
                self._row[moved] = row
            self._ids.pop()
            self._sources.pop()
            dropped = True
        if dropped:
            self._source_arr = None
        return dropped

    def delete(self, ids: list[str]) -> None:
        if ids and self._drop(ids):
            self._save()

    def clear(self) -> None:
        self._ids, self._sources, self._row = [], [], {}
        self._source_arr = None
        self._buf = np.zeros((0, 0), dtype=np.float32)
        self._save()

    def ids(self) -> set[str]:
        return set(self._ids)

    def count(self) -> int:
        return len(self._ids)


class ChromaVectorStore:
    backend = "chromadb"
    _BATCH = 1000

    def __init__(self, path: str | Path | None, namespace: str):
        import chromadb
        from chromadb.config import Settings

        settings = Settings(anonymized_telemetry=False)  # local-first: no usage pings
        if path:
            self.client = chromadb.PersistentClient(path=str(path), settings=settings)
        else:
            self.client = chromadb.EphemeralClient(settings=settings)
        self.name = f"findthat_{namespace}"
        self.collection = self._open()

    def _open(self):
        return self.client.get_or_create_collection(
            self.name, metadata={"hnsw:space": "cosine"}, embedding_function=None
        )

    def add(self, ids: list[str], vectors: np.ndarray, sources: list[str]) -> None:
        vectors = np.asarray(vectors, dtype=np.float32)
        for start in range(0, len(ids), self._BATCH):
            end = start + self._BATCH
            self.collection.upsert(
                ids=ids[start:end],
                embeddings=vectors[start:end].tolist(),
                metadatas=[{"source_type": s} for s in sources[start:end]],
            )

    def query(self, vector: np.ndarray, k: int, source_types: list[str] | None = None,
              allowed: set[str] | None = None) -> dict[str, float]:
        n = self.collection.count()
        if n == 0 or k <= 0:
            return {}
        where = None
        if source_types:
            where = ({"source_type": source_types[0]} if len(source_types) == 1
                     else {"source_type": {"$in": list(source_types)}})
        # Chroma can't restrict to a large id set cheaply: fetch more, then filter.
        fetch = k if allowed is None else min(n, max(k * 5, 200))
        res = self.collection.query(
            query_embeddings=[np.asarray(vector, dtype=np.float32).tolist()],
            n_results=min(fetch, n),
            where=where,
            include=["distances"],
        )
        # Cosine distance -> similarity, the same scale as the NumPy store.
        out = {i: 1.0 - float(d) for i, d in zip(res["ids"][0], res["distances"][0])
               if allowed is None or i in allowed}
        return dict(list(out.items())[:k])

    def delete(self, ids: list[str]) -> None:
        ids = list(ids)
        for start in range(0, len(ids), self._BATCH):
            self.collection.delete(ids=ids[start:start + self._BATCH])

    def clear(self) -> None:
        self.client.delete_collection(self.name)
        self.collection = self._open()

    def ids(self) -> set[str]:
        return set(self.collection.get(include=[])["ids"])

    def count(self) -> int:
        return self.collection.count()


def namespace_for(embedder_name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", embedder_name).strip("_")[:40] or "default"


def open_vector_store(path: str | Path | None, embedder_name: str, prefer_chroma: bool = False):
    """The in-memory NumPy store by default (fastest at FindThat's scale);
    ChromaDB when asked for and installed. `path=None` keeps it in memory."""
    namespace = namespace_for(embedder_name)
    if prefer_chroma:
        try:
            return ChromaVectorStore(Path(path) / "chroma" if path else None, namespace)
        except Exception as exc:  # not installed, or fails to start on this machine
            log.warning("ChromaDB unavailable (%s); using the NumPy vector store", exc)
    return NumpyVectorStore(path, namespace)
