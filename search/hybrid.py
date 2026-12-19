"""Hybrid search: meaning + keywords + entity links, fused, filtered, explained.

    from search.hybrid import search
    response = search(index, "AI internship screenshot last week python langgraph")
    for r in response.results:
        print(r.item.title, r.why)          # ["mentions Python, LangGraph", "Screenshot · Tue 15 Dec"]
    response.timings                         # ms per stage

How a query runs (all local, no LLM call):
1. search/query_parser.py reads filters: dates ("last week"), sources ("screenshot").
2. Three retrievers run on the filtered candidates:
   - semantic: query embedding vs stored embeddings (in-memory, exact)
   - keyword:  SQLite FTS5 with BM25 (exact words, names, numbers, URLs)
   - entities: items linked to entities the query names (storage/entities.py)
3. Reciprocal Rank Fusion merges the three rankings; an item found by several
   retrievers rises. RRF needs no score calibration between retrievers.
4. Chunks of one document are grouped; the best chunk stands for it.
5. Every result says why it matched.

`keyword_only()` is the instant path (a few ms) for results while typing.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from search.query_parser import ParsedQuery, parse
from storage.entities import query_candidates
from storage.index import Index
from storage.models import SOURCE_LABELS, Item

RRF_K = 60
POOL = 100  # candidates each retriever contributes
WEIGHTS = {"semantic": 1.0, "keyword": 1.0, "entity": 0.8}
RETRIEVERS = tuple(WEIGHTS)
# Semantic search always returns *something*; below this cosine similarity a
# match is noise. Measured on the demo data: related pairs score 0.55-0.86,
# unrelated ones -0.1-0.21, for all three embedders. An embedder can set its own.
MIN_SIMILARITY = 0.25


@dataclass
class Result:
    item: Item
    score: float
    why: list[str]
    matched_by: list[str]            # which retrievers found it
    thumbnail: Path | None = None


@dataclass
class SearchResponse:
    query: ParsedQuery
    results: list[Result]
    timings: dict[str, float] = field(default_factory=dict)  # milliseconds

    def __len__(self) -> int:
        return len(self.results)


def _epoch(dt: datetime | None) -> float | None:
    return dt.timestamp() if dt else None


def rrf(rankings: dict[str, list[str]], weights: dict[str, float] | None = None,
        k: int = RRF_K) -> dict[str, float]:
    """Reciprocal Rank Fusion: score(id) = sum over rankings of w / (k + rank)."""
    weights = weights or {}
    scores: dict[str, float] = {}
    for name, ids in rankings.items():
        w = weights.get(name, 1.0)
        for rank, item_id in enumerate(ids, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + w / (k + rank)
    return scores


def search(index: Index, query: str, k: int = 20, *, now: datetime | None = None,
           retrievers: tuple[str, ...] = RETRIEVERS, group: bool = True) -> SearchResponse:
    clock = _Clock()
    parsed = parse(query, now)
    since, until = _epoch(parsed.since), _epoch(parsed.until)
    sources = parsed.source_types or None
    clock.lap("parse")

    if not parsed.terms:  # only filters, e.g. "screenshots from yesterday": newest first
        if not parsed.has_filters:
            return SearchResponse(parsed, [], clock.done())
        ids = index.db.recent(k * 3, source_types=sources, since=since, until=until)
        results = _build(index, parsed, {i: 1.0 / (n + 1) for n, i in enumerate(ids)}, {}, k, group)
        clock.lap("fetch")
        return SearchResponse(parsed, results, clock.done())

    rankings: dict[str, list[str]] = {}
    matched: dict[str, dict] = {}

    if "semantic" in retrievers and parsed.text:
        allowed = None
        if since is not None or until is not None:
            allowed = index.db.filter_ids(sources, since, until) or set()
        if allowed is None or allowed:
            hits = index.semantic(parsed.text, k=POOL, source_types=sources, allowed=allowed)
            floor = getattr(index.embedder, "min_similarity", MIN_SIMILARITY)
            hits = {i: sim for i, sim in hits.items() if sim >= floor}
            rankings["semantic"] = list(hits)
            matched["semantic"] = hits
        clock.lap("semantic")

    if "keyword" in retrievers:
        hits = index.db.keyword(parsed.terms, POOL, source_types=sources, since=since, until=until)
        rankings["keyword"] = list(hits)
        matched["keyword"] = hits
        clock.lap("keyword")

    if "entity" in retrievers:
        known = index.db.entities_named(query_candidates(parsed.text))
        hits = index.db.entity_items(known, POOL * 2, source_types=sources, since=since, until=until) \
            if known else {}
        rankings["entity"] = list(hits)
        matched["entity"] = hits
        clock.lap("entity")

    fused = rrf(rankings, WEIGHTS)
    results = _build(index, parsed, fused, matched, k, group)
    clock.lap("fuse")
    return SearchResponse(parsed, results, clock.done())


def keyword_only(index: Index, query: str, k: int = 10, *,
                 now: datetime | None = None) -> SearchResponse:
    """Instant results while the user types: keyword index only, last word as a prefix."""
    clock = _Clock()
    parsed = parse(query, now)
    hits = index.db.keyword(parsed.terms, k * 3, prefix_last=True,
                            source_types=parsed.source_types or None,
                            since=_epoch(parsed.since), until=_epoch(parsed.until))
    results = _build(index, parsed, {i: s for i, s in hits.items()}, {"keyword": hits}, k, True)
    clock.lap("keyword")
    return SearchResponse(parsed, results, clock.done())


def _build(index: Index, parsed: ParsedQuery, scores: dict[str, float],
           matched: dict[str, dict], k: int, group: bool) -> list[Result]:
    ranked = sorted(scores, key=scores.__getitem__, reverse=True)[:max(k * 5, 50)]
    items = index.get_many(ranked)
    out: list[Result] = []
    seen_docs: set[str] = set()
    for item_id in ranked:
        item = items.get(item_id)
        if item is None:
            continue
        doc = item.parent_id or item.id
        if group and doc in seen_docs:
            continue
        seen_docs.add(doc)
        by = [name for name, hits in matched.items() if item_id in hits]
        out.append(Result(item, scores[item_id], explain(item, parsed, matched, by),
                          by, index.thumbnail(item.id) if item.source_type == "screenshot" else None))
        if len(out) >= k:
            break
    return out


def explain(item: Item, parsed: ParsedQuery, matched: dict[str, dict], by: list[str]) -> list[str]:
    """Short reasons a result matched, most telling first."""
    why: list[str] = []
    entities = matched.get("entity", {}).get(item.id) or []
    if entities:
        why.append("mentions " + ", ".join(entities[:4]))
    if "keyword" in by:
        text = item.search_text().lower()
        named = {e.lower() for e in entities}
        words = [t for t in parsed.terms if t in text and t not in named]
        if words:
            why.append("contains " + ", ".join(f'"{w}"' for w in words[:4]))
    if by == ["semantic"]:
        why.append("similar in meaning")
    where = SOURCE_LABELS.get(item.source_type, item.source_type)
    try:
        where += " · " + item.dt.strftime("%a %d %b %Y")
    except (ValueError, TypeError):
        pass
    if item.location:
        where += f" · {item.location}"
    if parsed.time_label:
        where += f" ({parsed.time_label})"
    why.append(where)
    return why


class _Clock:
    def __init__(self) -> None:
        self.start = self.last = time.perf_counter()
        self.laps: dict[str, float] = {}

    def lap(self, name: str) -> None:
        now = time.perf_counter()
        self.laps[name] = round((now - self.last) * 1000, 3)
        self.last = now

    def done(self) -> dict[str, float]:
        self.laps["total"] = round((time.perf_counter() - self.start) * 1000, 3)
        return self.laps
