"""Second-stage reranking with a local cross-encoder, plus helpers for rank fusion.

The first stage (vectors, keywords, entity links, images) is built for
recall: it is cheap and casts a wide net. A cross-encoder reads the query
and each candidate together, so it judges relevance far better than vector
distance, but costs a few ms per candidate; it only sees the fused top few
dozen. Its score is also what lets search say "nothing matches well"
instead of padding the page with unrelated items.

Model: ms-marco-MiniLM-L-6-v2 as ONNX via fastembed (about 80 MB, downloaded
on first use, then offline).

Off for ordinary searches by default: on scripts/bench.py it added one hit
in 115 at 1,000 items and none at 10,000, for 75-95 ms per search. It is
used to choose the sources of a written answer (search/answer.py), where a
second more doesn't matter. `FINDTHAT_RERANK=1` turns it on for every search.
"""

from __future__ import annotations

import importlib.util
import logging
import math
import os
import threading
from functools import lru_cache

log = logging.getLogger(__name__)

MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
RRF_K = 60


def rrf(rankings: list[list[str]], k: int = RRF_K) -> dict[str, float]:
    """Reciprocal Rank Fusion: each list votes 1 / (k + rank) for its items.

    Rank-based, so it fuses lists whose scores are not comparable (cosine,
    BM25, link counts, CLIP similarity) without tuning a weight per list.
    """
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, item_id in enumerate(ranking, start=1):
            fused[item_id] = fused.get(item_id, 0.0) + 1.0 / (k + rank)
    return fused


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


class Reranker:
    name = "ms-marco-MiniLM-L-6-v2"

    def __init__(self) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self._model = TextCrossEncoder(MODEL)
        self._lock = threading.Lock()

    def scores(self, query: str, passages: list[str]) -> list[float]:
        """Relevance of each passage to the query, 0..1."""
        if not passages:
            return []
        with self._lock:
            raw = list(self._model.rerank(query, passages, batch_size=32))
        return [sigmoid(float(r)) for r in raw]


@lru_cache(maxsize=1)
def load_reranker() -> Reranker | None:
    """The model itself, whatever the setting (used by the answer step)."""
    if importlib.util.find_spec("fastembed") is None:
        return None
    try:
        return Reranker()
    except Exception as exc:
        log.warning("Reranker unavailable (%s)", exc)
        return None


def get_reranker() -> Reranker | None:
    if os.environ.get("FINDTHAT_RERANK", "0") == "0":
        return None
    return load_reranker()
