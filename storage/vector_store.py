"""Vector storage for semantic search.

The default is a NumPy store: exact search over vectors held in memory and
saved to disk, which at FindThat's scale (up to ~100k items) is faster than an
approximate index. ChromaDB is kept as an option (prefer_chroma=True). Both
store vectors we compute ourselves, so the embedding model stays under
FindThat's control.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


class NumpyVectorStore:
    """Exact search over a float32 matrix held in memory.

    Up to roughly 100k items one matrix-vector product takes a few
    milliseconds: faster than an approximate index, and it never misses.
    Rows grow in place (capacity doubles) and a delete moves the last row
    into the gap, so indexing one file never copies the whole matrix.
    """

    backend = "numpy"

    def __init__(self, path: str | Path | None, namespace: str):
        self.file = Path(path) / f"vectors_{namespace}.npz" if path else None
        self.ids: list[str] = []
        self.sources: list[str] = []
        self._row: dict[str, int] = {}
        self._source_arr: np.ndarray | None = None
        self._buf = np.zeros((0, 0), dtype=np.float32)
        if self.file and self.file.exists():
            try:
                data = np.load(self.file, allow_pickle=False)
                self.ids = [str(i) for i in data["ids"]]
                self.sources = [str(s) for s in data["sources"]]
                self._buf = np.ascontiguousarray(data["matrix"], dtype=np.float32)
                if len(self._buf) != len(self.ids):
                    raise ValueError("ids and vectors differ in length")
                self._row = {i: n for n, i in enumerate(self.ids)}
            except (OSError, ValueError, KeyError) as exc:
                # The engine re-embeds from SQLite when the counts don't match.
                log.warning("Ignoring unreadable vector file %s (%s)", self.file, exc)
                self.ids, self.sources, self._row = [], [], {}
                self._buf = np.zeros((0, 0), dtype=np.float32)

    @property
    def matrix(self) -> np.ndarray:
        return self._buf[:len(self.ids)]

    def _save(self) -> None:
        if self.file:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_name(self.file.stem + ".tmp.npz")
            np.savez(tmp, ids=np.array(self.ids, dtype=str),
                     sources=np.array(self.sources, dtype=str), matrix=self.matrix)
            tmp.replace(self.file)

    def add(self, ids: list[str], vectors: np.ndarray, sources: list[str]) -> None:
        if not ids:
            return
        vectors = np.asarray(vectors, dtype=np.float32)
        if self._buf.shape[1:] != vectors.shape[1:]:
            if self.ids:
                raise ValueError("vector size differs from the stored vectors")
            self._buf = np.zeros((0, vectors.shape[1]), dtype=np.float32)
        for item_id, vector, source in zip(ids, vectors, sources):
            row = self._row.get(item_id)
            if row is None:
                row = len(self.ids)
                if row >= len(self._buf):
                    grown = np.zeros((max(64, 2 * len(self._buf)), vectors.shape[1]), dtype=np.float32)
                    grown[:row] = self._buf[:row]
                    self._buf = grown
                self.ids.append(item_id)
                self.sources.append(source)
                self._row[item_id] = row
            else:
                self.sources[row] = source
            self._buf[row] = vector
        self._source_arr = None
        self._save()

    def query(self, vector: np.ndarray, k: int, source_type: str | None = None) -> dict[str, float]:
        """Top k ids by cosine similarity, best first."""
        n = len(self.ids)
        if not n or k <= 0:
            return {}
        sims = self.matrix @ np.asarray(vector, dtype=np.float32)
        if source_type:
            if self._source_arr is None:
                self._source_arr = np.array(self.sources)
            sims = np.where(self._source_arr == source_type, sims, -np.inf)
        k = min(k, n)
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        return {self.ids[i]: float(sims[i]) for i in top if np.isfinite(sims[i])}

    def similarities(self, ids: list[str], vector: np.ndarray) -> dict[str, float]:
        """Similarity of stored items to `vector`, without re-embedding them."""
        rows = [(i, self._row[i]) for i in ids if i in self._row]
        if not rows:
            return {}
        sims = self._buf[[r for _, r in rows]] @ np.asarray(vector, dtype=np.float32)
        return {i: float(s) for (i, _), s in zip(rows, sims)}

    def vector(self, item_id: str) -> np.ndarray | None:
        """The stored vector of one item (a copy), or None."""
        row = self._row.get(item_id)
        return None if row is None else self._buf[row].copy()

    def delete(self, ids: list[str], save: bool = True) -> None:
        dropped = False
        for item_id in ids:
            row = self._row.pop(item_id, None)
            if row is None:
                continue
            last = len(self.ids) - 1
            if row != last:  # move the last row into the gap
                moved = self.ids[last]
                self.ids[row] = moved
                self.sources[row] = self.sources[last]
                self._buf[row] = self._buf[last]
                self._row[moved] = row
            self.ids.pop()
            self.sources.pop()
            dropped = True
        if dropped:
            self._source_arr = None
            if save:
                self._save()

    def clear(self) -> None:
        self.ids, self.sources, self._row = [], [], {}
        self._source_arr = None
        self._buf = np.zeros((0, 0), dtype=np.float32)
        self._save()

    def count(self) -> int:
        return len(self.ids)


class ChromaVectorStore:
    backend = "chromadb"

    def __init__(self, path: str | Path | None, namespace: str):
        import chromadb

        self.client = chromadb.PersistentClient(path=str(path)) if path else chromadb.EphemeralClient()
        self.name = f"findthat_{namespace}"
        self.collection = self.client.get_or_create_collection(
            self.name, metadata={"hnsw:space": "cosine"}
        )

    def add(self, ids: list[str], vectors: np.ndarray, sources: list[str]) -> None:
        for start in range(0, len(ids), 1000):
            end = start + 1000
            self.collection.upsert(
                ids=ids[start:end],
                embeddings=vectors[start:end].tolist(),
                metadatas=[{"source_type": s} for s in sources[start:end]],
            )

    def query(self, vector: np.ndarray, k: int, source_type: str | None = None) -> dict[str, float]:
        n = self.collection.count()
        if n == 0:
            return {}
        res = self.collection.query(
            query_embeddings=[vector.tolist()],
            n_results=min(k, n),
            where={"source_type": source_type} if source_type else None,
        )
        return {i: 1.0 - float(d) for i, d in zip(res["ids"][0], res["distances"][0])}

    def similarities(self, ids: list[str], vector: np.ndarray) -> dict[str, float]:
        if not ids:
            return {}
        got = self.collection.get(ids=list(ids), include=["embeddings"])
        vec = np.asarray(vector, dtype=np.float32)
        return {i: float(np.asarray(e, dtype=np.float32) @ vec)
                for i, e in zip(got["ids"], got["embeddings"])}

    def vector(self, item_id: str) -> np.ndarray | None:
        got = self.collection.get(ids=[item_id], include=["embeddings"])
        if not len(got["ids"]):
            return None
        return np.asarray(got["embeddings"][0], dtype=np.float32)

    def delete(self, ids: list[str]) -> None:
        if ids:
            self.collection.delete(ids=ids)

    def clear(self) -> None:
        self.client.delete_collection(self.name)
        self.collection = self.client.get_or_create_collection(
            self.name, metadata={"hnsw:space": "cosine"}
        )

    def count(self) -> int:
        return self.collection.count()


def open_vector_store(path: str | Path | None, embedder_name: str, prefer_chroma: bool = False):
    """The in-memory NumPy store by default: at FindThat's scale exact search
    is faster than an approximate index. ChromaDB with prefer_chroma=True."""
    # One collection per embedding model, so vectors of different sizes never mix.
    namespace = re.sub(r"[^a-zA-Z0-9]+", "_", embedder_name).strip("_")[:40]
    if prefer_chroma:
        try:
            return ChromaVectorStore(path, namespace)
        except Exception as exc:
            log.warning("ChromaDB unavailable (%s); using NumPy vector store", exc)
    return NumpyVectorStore(path, namespace)
