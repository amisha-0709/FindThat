"""Vector storage for semantic search.

ChromaDB is used when it is installed; otherwise a small NumPy store saved to
disk does the same job. Both store vectors we compute ourselves, so the
embedding model stays under FindThat's control.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


class NumpyVectorStore:
    backend = "numpy"

    def __init__(self, path: str | Path | None, namespace: str):
        self.file = Path(path) / f"vectors_{namespace}.npz" if path else None
        self.ids: list[str] = []
        self.sources: list[str] = []
        self.matrix = np.zeros((0, 0), dtype=np.float32)
        if self.file and self.file.exists():
            data = np.load(self.file, allow_pickle=False)
            self.ids = list(data["ids"])
            self.sources = list(data["sources"])
            self.matrix = data["matrix"]

    def _save(self) -> None:
        if self.file:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            np.savez(self.file, ids=np.array(self.ids, dtype=str),
                     sources=np.array(self.sources, dtype=str), matrix=self.matrix)

    def add(self, ids: list[str], vectors: np.ndarray, sources: list[str]) -> None:
        if not ids:
            return
        self.delete(ids, save=False)
        if self.matrix.size == 0:
            self.matrix = vectors.astype(np.float32)
        else:
            self.matrix = np.vstack([self.matrix, vectors.astype(np.float32)])
        self.ids.extend(ids)
        self.sources.extend(sources)
        self._save()

    def query(self, vector: np.ndarray, k: int, source_type: str | None = None) -> dict[str, float]:
        if not self.ids:
            return {}
        sims = self.matrix @ vector.astype(np.float32)
        order = np.argsort(-sims)
        out: dict[str, float] = {}
        for idx in order:
            if source_type and self.sources[idx] != source_type:
                continue
            out[self.ids[idx]] = float(sims[idx])
            if len(out) >= k:
                break
        return out

    def delete(self, ids: list[str], save: bool = True) -> None:
        drop = set(ids)
        keep = [i for i, x in enumerate(self.ids) if x not in drop]
        if len(keep) != len(self.ids):
            self.ids = [self.ids[i] for i in keep]
            self.sources = [self.sources[i] for i in keep]
            self.matrix = self.matrix[keep] if keep else np.zeros((0, 0), dtype=np.float32)
            if save:
                self._save()

    def clear(self) -> None:
        self.ids, self.sources = [], []
        self.matrix = np.zeros((0, 0), dtype=np.float32)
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


def open_vector_store(path: str | Path | None, embedder_name: str, prefer_chroma: bool = True):
    # One collection per embedding model, so vectors of different sizes never mix.
    namespace = re.sub(r"[^a-zA-Z0-9]+", "_", embedder_name).strip("_")[:40]
    if prefer_chroma:
        try:
            return ChromaVectorStore(path, namespace)
        except Exception as exc:
            log.warning("ChromaDB unavailable (%s); using NumPy vector store", exc)
    return NumpyVectorStore(path, namespace)
