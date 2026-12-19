"""Hybrid ranking: semantic + keyword + temporal + metadata (spec, Module E).

The weights are the spec's proposed starting point, not tuned values.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime

from search.query_parser import ParsedQuery
from storage.models import Item

WEIGHTS = {"semantic": 0.55, "keyword": 0.25, "temporal": 0.15, "metadata": 0.05}

STRONG_MATCH = 0.50
GOOD_MATCH = 0.35

_TOKEN = re.compile(r"[a-z0-9₹$][a-z0-9₹$+#]*")


def tokenize(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower().replace(",", "")))


def keyword_hits(keyword: str, tokens: set[str], text_lower: str) -> bool:
    kw = keyword.lower().replace(",", "")
    if " " in kw or not kw.isalnum():
        return kw in text_lower
    if kw in tokens or kw + "s" in tokens:  # "job" ~ "jobs"
        return True
    # Light stemming: "internships" ~ "internship", "bookmarked" ~ "bookmark".
    if len(kw) >= 5:
        stem = kw[:-1] if kw.endswith("s") else kw
        return any(t.startswith(stem[: max(5, len(stem) - 2)]) for t in tokens)
    return False


@dataclass
class Scored:
    item: Item
    score: float
    parts: dict[str, float]
    reasons: list[str] = field(default_factory=list)

    @property
    def strength(self) -> str:
        if self.score >= STRONG_MATCH:
            return "Strong match"
        if self.score >= GOOD_MATCH:
            return "Good match"
        return "Possible match"


@dataclass
class Doc:
    """An item's search text, lower-cased and tokenised once per search."""
    item: Item
    text: str
    tokens: set[str]

    @classmethod
    def of(cls, item: Item) -> "Doc":
        text = item.search_text().lower()
        return cls(item, text, tokenize(text))


def idf_table(docs: list[Doc], keywords: list[str]) -> dict[str, float]:
    """Rare keywords count for more than common ones."""
    n = max(len(docs), 1)
    table = {}
    for kw in keywords:
        df = sum(1 for d in docs if keyword_hits(kw, d.tokens, d.text))
        table[kw] = math.log(1 + n / (1 + df))
    return table


def keyword_score(doc: Doc, keywords: list[str], idf: dict[str, float]) -> tuple[float, list[str]]:
    if not keywords:
        return 0.0, []
    matched = [kw for kw in keywords if keyword_hits(kw, doc.tokens, doc.text)]
    total = sum(idf.get(k, 1.0) for k in keywords)
    got = sum(idf.get(k, 1.0) for k in matched)
    return (got / total if total else 0.0), matched


def temporal_score(item: Item, q: ParsedQuery, now: datetime) -> tuple[float, str | None]:
    try:
        when = item.dt
    except (ValueError, TypeError):
        return 0.0, None
    if q.date_start and q.date_end:
        if q.date_start <= when <= q.date_end:
            return 1.0, f"Seen {humanize_age(when, now)}, matching “{q.date_label.replace('_', ' ')}”"
        gap = (q.date_start - when).days if when < q.date_start else (when - q.date_end).days
        return math.exp(-max(gap, 0) / 2.0) * 0.8, None
    # No date in the query: a mild preference for recent things.
    age_days = max((now - when).total_seconds() / 86400, 0)
    return 0.5 * math.exp(-age_days / 30), None


def metadata_score(item: Item, q: ParsedQuery) -> tuple[float, list[str]]:
    checks: list[float] = []
    reasons: list[str] = []
    if q.visual_attributes:
        visual = " ".join(item.visual_attributes + [item.description]).lower()
        hits = [v for v in q.visual_attributes if v in visual]
        checks.append(len(hits) / len(q.visual_attributes))
        if hits:
            reasons.append("Looks " + " and ".join(hits))
    if q.source_hints:
        checks.append(1.0 if item.source_type in q.source_hints else 0.0)
    if not checks:
        return 0.0, reasons
    return sum(checks) / len(checks), reasons


def humanize_age(when: datetime, now: datetime) -> str:
    days = (now.date() - when.date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{days // 7} weeks ago"
    return when.strftime("%d %b %Y")


def score_item(doc: Doc, semantic: float, q: ParsedQuery, idf: dict[str, float],
               now: datetime) -> Scored:
    item = doc.item
    sem = max(0.0, min(1.0, semantic))
    kw, matched = keyword_score(doc, q.keywords, idf)
    tmp, time_reason = temporal_score(item, q, now)
    meta, meta_reasons = metadata_score(item, q)
    parts = {"semantic": sem, "keyword": kw, "temporal": tmp, "metadata": meta}
    total = sum(WEIGHTS[k] * v for k, v in parts.items())

    reasons: list[str] = []
    if matched:
        reasons.append("Mentions " + ", ".join(matched[:5]))
    if sem >= 0.35:
        reasons.append(f"Close in meaning to “{q.semantic_query}”")
    reasons.extend(meta_reasons)
    if time_reason:
        reasons.append(time_reason)
    if item.location:
        reasons.append(f"Best section: {item.location}")
    if not reasons:
        reasons.append("Loosely related to your description")
    return Scored(item=item, score=total, parts=parts, reasons=reasons)
