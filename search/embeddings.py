"""Text embeddings.

The default is a local Sentence Transformers model, so search works offline once
the model has been downloaded. If the package or the model is unavailable,
FindThat falls back to a small hashing embedder: much weaker at meaning, but it
keeps the app and the tests running anywhere.
Set FINDTHAT_EMBEDDER=hash to force the fallback.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from functools import lru_cache

import numpy as np

log = logging.getLogger(__name__)

DEFAULT_MODEL = os.getenv("FINDTHAT_EMBEDDING_MODEL", "all-MiniLM-L6-v2")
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

    def encode(self, texts: list[str]) -> np.ndarray:
        vecs = self.model.encode(texts, batch_size=32, show_progress_bar=False)
        return _normalize(np.asarray(vecs, dtype=np.float32))


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


@lru_cache(maxsize=1)
def get_embedder():
    if os.getenv("FINDTHAT_EMBEDDER", "").lower() == "hash":
        return HashingEmbedder()
    try:
        return SentenceTransformerEmbedder()
    except Exception as exc:  # package missing, model download blocked, ...
        log.warning("Sentence Transformers unavailable (%s); using hashing fallback", exc)
        return HashingEmbedder()
