"""Text embeddings.

Turning the query into a vector is the one model call on every search, so the
default is a static Model2Vec model: about 1 ms per query on a CPU, no torch,
a ~30 MB download, and it loads in about a second. Sentence Transformers
(MiniLM) is better at meaning but needs torch and takes several seconds to load;
pick it with FINDTHAT_EMBEDDER=minilm. If neither is available, a small hashing
embedder keeps the app and the tests running anywhere (FINDTHAT_EMBEDDER=hash).

    FINDTHAT_EMBEDDER = model2vec (default) | minilm | hash
    FINDTHAT_EMBEDDING_MODEL = model name for the chosen embedder

Every model gets its own vector collection, so switching just re-embeds.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from functools import lru_cache

import numpy as np

log = logging.getLogger(__name__)

MODEL2VEC_MODEL = "minishlab/potion-base-8M"
MINILM_MODEL = "all-MiniLM-L6-v2"
DEFAULT_MODEL = MINILM_MODEL  # kept for callers of SentenceTransformerEmbedder()
_TOKEN = re.compile(r"[a-z0-9₹$]+")


class HashingEmbedder:
    """Bag of words and character trigrams hashed into a fixed-size vector."""

    name = "hashing-fallback"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _features(self, text: str) -> list[str]:
        words = _TOKEN.findall(text.lower())
        feats = list(words)
        for w in words:
            padded = f"#{w}#"
            feats.extend(padded[i:i + 3] for i in range(len(padded) - 2))
        return feats

    def encode(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        # Stable across runs and machines (Python's hash() is randomised).
        for row, text in enumerate(texts):
            for f in self._features(text):
                h = int(hashlib.md5(f.encode()).hexdigest()[:8], 16)
                out[row, h % self.dim] += 1.0 if (h >> 31) & 1 else -1.0
        return _normalize(out)


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str = DEFAULT_MODEL):
        from sentence_transformers import SentenceTransformer  # heavy import

        self.model = SentenceTransformer(model_name)
        self.name = model_name
        self.dim = int(self.model.get_sentence_embedding_dimension() or 0)

    def encode(self, texts: list[str]) -> np.ndarray:
        vecs = self.model.encode(texts, batch_size=32, show_progress_bar=False)
        return _normalize(np.asarray(vecs, dtype=np.float32))


class Model2VecEmbedder:
    """Static embeddings: a word-vector lookup and a mean, no neural network
    at query time. See https://github.com/MinishLab/model2vec."""

    def __init__(self, model_name: str = MODEL2VEC_MODEL):
        from model2vec import StaticModel

        self.model = StaticModel.from_pretrained(model_name)
        self.name = model_name
        self.dim = int(self.model.dim)

    def encode(self, texts: list[str]) -> np.ndarray:
        vecs = self.model.encode(list(texts), show_progress_bar=False)
        return _normalize(np.asarray(vecs, dtype=np.float32))


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


@lru_cache(maxsize=1)
def get_embedder():
    """The process-wide embedder, loaded once. Falls back down the list
    model2vec -> minilm -> hash when a package or model download is missing."""
    choice = os.getenv("FINDTHAT_EMBEDDER", "model2vec").lower()
    model = os.getenv("FINDTHAT_EMBEDDING_MODEL")
    if choice == "hash":
        return HashingEmbedder()
    order = ["minilm", "model2vec"] if choice in ("minilm", "sentence-transformers", "st") \
        else ["model2vec", "minilm"]
    for name in order:
        try:
            if name == "model2vec":
                return Model2VecEmbedder(model if model and choice == name else MODEL2VEC_MODEL)
            return SentenceTransformerEmbedder(model if model and choice != "model2vec" else MINILM_MODEL)
        except Exception as exc:  # package missing, model download blocked, ...
            log.warning("%s embedder unavailable (%s)", name, exc)
    log.warning("No embedding model available; using the hashing fallback")
    return HashingEmbedder()
