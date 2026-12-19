"""Turns a remembered description into a structured query (spec, Module E).

Rule-based and fully offline: it pulls out dates ("last week", "3 days ago"),
source words ("screenshot", "PDF", "bookmarked"), colours and keywords.
An optional LLM interpreter can be added later behind the same ParsedQuery.

    python -m search.query_parser "that purple website I saw last week"
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

COLOURS = {
    "red", "orange", "yellow", "green", "blue", "purple", "violet", "pink", "black",
    "white", "grey", "gray", "brown", "teal", "cyan", "dark", "light", "beige", "gold",
}

STOPWORDS = {
    "a", "an", "the", "that", "this", "those", "these", "i", "me", "my", "we", "you", "it",
    "is", "was", "were", "be", "been", "am", "are", "of", "on", "in", "at", "to", "for",
    "from", "with", "about", "and", "or", "by", "as", "some", "one", "thing", "something",
    "saw", "seen", "see", "viewed", "remember", "think", "maybe", "where", "what", "which",
    "find", "found", "looking", "look", "had", "have", "has", "there", "explaining",
    "mentioning", "requiring", "needing", "needed", "need", "showing", "did", "do", "when", "ago", "recently", "like",
    "could", "would", "can", "get", "got", "just", "really", "kind", "sort", "time",
    "website", "site", "page", "webpage", "article", "tool",
    # Verbs that only say where something was seen; they become source hints.
    "visited", "browsed", "opened", "saved",
}

# Words that name a source explicitly become hard filters ...
SOURCE_FILTER_WORDS = {
    "screenshot": "screenshot", "screenshots": "screenshot", "screengrab": "screenshot",
    "pdf": "file", "pdfs": "file", "document": "file", "documents": "file", "doc": "file",
    "docx": "file", "file": "file", "files": "file",
    "bookmark": "bookmark", "bookmarks": "bookmark", "bookmarked": "bookmark",
    "history": "history",
}
# ... while vaguer words only nudge the ranking.
SOURCE_HINT_WORDS = {
    "website": "history", "site": "history", "webpage": "history", "page": "history",
    "visited": "history", "browsed": "history", "opened": "history",
    "image": "screenshot", "picture": "screenshot", "photo": "screenshot", "diagram": "screenshot",
    "saved": "bookmark", "article": "bookmark",
    "slides": "file", "paper": "file", "report": "file", "notes": "file",
}

_WORD = re.compile(r"[a-z0-9₹$][a-z0-9₹$,.\-+#]*", re.I)
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "ten": 10, "a couple of": 2, "a few": 3, "few": 3}


@dataclass
class ParsedQuery:
    raw: str
    semantic_query: str
    keywords: list[str] = field(default_factory=list)
    date_label: str | None = None
    date_start: datetime | None = None
    date_end: datetime | None = None
    source_type: str | None = None          # hard filter
    source_hints: list[str] = field(default_factory=list)  # soft boost
    visual_attributes: list[str] = field(default_factory=list)
    interpreter: str = "rules"

    def to_dict(self) -> dict:
        return {
            "semantic_query": self.semantic_query,
            "keywords": self.keywords,
            "date_range": self.date_label,
            "date_start": self.date_start.isoformat(timespec="minutes") if self.date_start else None,
            "date_end": self.date_end.isoformat(timespec="minutes") if self.date_end else None,
            "source_type": self.source_type,
            "source_hints": self.source_hints,
            "visual_attributes": self.visual_attributes,
            "interpreter": self.interpreter,
        }


# --- dates -----------------------------------------------------------------
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
_MONTH_ALIASES = {m[:3]: m for m in MONTHS} | {"sept": "september"} | {m: m for m in MONTHS}
_MONTH_RE = "|".join(sorted(_MONTH_ALIASES, key=len, reverse=True))
_ORD = r"(\d{1,2})(?:st|nd|rd|th)?"


def _month_number(name: str) -> int:
    return MONTHS.index(_MONTH_ALIASES[name.lower()]) + 1


def _last_date_of(day: int, month: int | None, today: datetime) -> datetime | None:
    """The most recent past date with that day (and month), today included."""
    for back in range(0, 25):
        year, mon = today.year, today.month - back
        while mon < 1:
            mon += 12
            year -= 1
        if month and mon != month:
            continue
        try:
            d = today.replace(year=year, month=mon, day=day)
        except ValueError:  # 31 February
            continue
        if d <= today:
            return d
    return None

def _day_start(d: datetime) -> datetime:
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def resolve_date_label(label: str | None, now: datetime) -> tuple[datetime | None, datetime | None]:
    """Map labels like 'yesterday', 'last_week', 'last_3_days', '4_days_ago' to a range."""
    if not label:
        return None, None
    label = label.lower().strip()
    today = _day_start(now)
    if label == "today":
        return today, now
    if label == "yesterday":
        return today - timedelta(days=1), today
    if label == "this_week":
        return today - timedelta(days=today.weekday()), now
    if label == "last_week":
        return today - timedelta(days=7), now
    if label == "this_month":
        return today.replace(day=1), now
    if label == "last_month":
        return today - timedelta(days=31), now
    if label == "few_days_ago":
        return today - timedelta(days=6), today - timedelta(days=1)
    m = re.fullmatch(r"last_(\d+)_days", label)
    if m:
        return today - timedelta(days=int(m.group(1))), now
    m = re.fullmatch(r"(\d+)_days_ago", label)
    if m:
        day = today - timedelta(days=int(m.group(1)))
        return day, day + timedelta(days=1)
    m = re.fullmatch(r"(on|last)_(" + "|".join(WEEKDAYS) + ")", label)
    if m:  # "on tuesday": the latest one, today included; "last tuesday": before today
        back = (today.weekday() - WEEKDAYS.index(m.group(2))) % 7
        if m.group(1) == "last" and back == 0:
            back = 7
        day = today - timedelta(days=back)
        return day, day + timedelta(days=1)
    m = re.fullmatch(r"in_([a-z]+)(?:_(\d{4}))?", label)
    if m and m.group(1) in _MONTH_ALIASES:  # "in march": the latest March, or that year's
        month = _month_number(m.group(1))
        year = int(m.group(2)) if m.group(2) else (today.year if month <= today.month
                                                    else today.year - 1)
        start = datetime(year, month, 1)
        end = datetime(year + month // 12, month % 12 + 1, 1)
        return start, min(end, now)
    m = re.fullmatch(r"on_([a-z]+)_(\d{1,2})", label)
    if m and m.group(1) in _MONTH_ALIASES:  # "march 14", "14th of march"
        day = _last_date_of(int(m.group(2)), _month_number(m.group(1)), today)
        return (day, day + timedelta(days=1)) if day else (None, None)
    m = re.fullmatch(r"on_the_(\d{1,2})", label)
    if m:  # "on the 14th": the latest 14th
        day = _last_date_of(int(m.group(1)), None, today)
        return (day, day + timedelta(days=1)) if day else (None, None)
    m = re.fullmatch(r"(\d+)_weeks_ago", label)
    if m:
        start = today - timedelta(weeks=int(m.group(1)))
        return start - timedelta(days=3), start + timedelta(days=4)
    return None, None


_DATE_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\btoday\b|\bthis morning\b|\bearlier today\b"), "today"),
    (re.compile(r"\byesterday\b|\blast night\b"), "yesterday"),
    (re.compile(r"\bthis week\b"), "this_week"),
    (re.compile(r"\blast week\b|\bpast week\b|\bthe other week\b"), "last_week"),
    (re.compile(r"\bthis month\b"), "this_month"),
    (re.compile(r"\blast month\b|\bpast month\b"), "last_month"),
    (re.compile(r"\b(a few|few|a couple of|couple of) days ago\b"), "few_days_ago"),
]


def _extract_date(text: str) -> tuple[str | None, str]:
    lowered = text.lower()
    m = re.search(r"\b(\d+|two|three|four|five|six|seven|ten) days ago\b", lowered)
    if m:
        n = NUMBER_WORDS.get(m.group(1)) or int(m.group(1))
        return f"{n}_days_ago", lowered.replace(m.group(0), " ")
    m = re.search(r"\b(\d+|two|three|four|five|six) weeks ago\b", lowered)
    if m:
        n = NUMBER_WORDS.get(m.group(1)) or int(m.group(1))
        return f"{n}_weeks_ago", lowered.replace(m.group(0), " ")
    m = re.search(r"\b(?:last|past) (\d+|two|three|four|five|six|seven|ten) days\b", lowered)
    if m:
        n = NUMBER_WORDS.get(m.group(1)) or int(m.group(1))
        return f"last_{n}_days", lowered.replace(m.group(0), " ")
    for pattern, label in _DATE_PATTERNS:
        m = pattern.search(lowered)
        if m:
            return label, lowered.replace(m.group(0), " ")
    days = "|".join(WEEKDAYS)
    m = re.search(rf"\b(?:(last)\s+|(?:on|from|this past)\s+)?({days})\b", lowered)
    if m:
        return f"{'last' if m.group(1) else 'on'}_{m.group(2)}", lowered.replace(m.group(0), " ")
    m = re.search(rf"\b(?:on\s+)?({_MONTH_RE})\s+{_ORD}\b", lowered) or \
        re.search(rf"\b(?:on\s+)?(?:the\s+)?{_ORD}\s+(?:of\s+)?({_MONTH_RE})\b", lowered)
    if m:
        month, day = (m.group(1), m.group(2)) if not m.group(1).isdigit() else (m.group(2), m.group(1))
        return f"on_{_MONTH_ALIASES[month]}_{int(day)}", lowered.replace(m.group(0), " ")
    # A month name needs "in", "during"... before it: "may" and "march" are also words.
    m = re.search(rf"\b(?:in|during|from|back in|since|last)\s+({_MONTH_RE})\b(?:\s+(\d{{4}}))?",
                  lowered)
    if m:
        year = f"_{m.group(2)}" if m.group(2) else ""
        return f"in_{_MONTH_ALIASES[m.group(1)]}{year}", lowered.replace(m.group(0), " ")
    m = re.search(rf"\bon\s+the\s+{_ORD}\b", lowered)
    if m:
        return f"on_the_{int(m.group(1))}", lowered.replace(m.group(0), " ")
    return None, lowered


# --- rules -----------------------------------------------------------------
def parse_with_rules(query: str, now: datetime | None = None) -> ParsedQuery:
    now = now or datetime.now()
    date_label, rest = _extract_date(query)
    rest = re.sub(r"\bin my (browser )?history\b", " history ", rest)

    words = [w.strip(".,-") for w in _WORD.findall(rest)]
    source_type = None
    hints: list[str] = []
    colours: list[str] = []
    keywords: list[str] = []
    for w in words:
        lw = w.lower()
        if lw in SOURCE_FILTER_WORDS and source_type is None:
            source_type = SOURCE_FILTER_WORDS[lw]
            # "PDF" and "doc" are also useful keywords for documents.
            if lw in ("pdf", "docx"):
                keywords.append(lw)
            continue
        if lw in SOURCE_HINT_WORDS and SOURCE_HINT_WORDS[lw] not in hints:
            hints.append(SOURCE_HINT_WORDS[lw])
        if lw in COLOURS:
            colours.append("grey" if lw == "gray" else lw)
        if lw in STOPWORDS or len(lw) < 2:
            continue
        if lw not in keywords:
            keywords.append(lw)

    semantic = " ".join(w for w in words if w.lower() not in STOPWORDS and w.lower() not in SOURCE_FILTER_WORDS)
    start, end = resolve_date_label(date_label, now)
    return ParsedQuery(
        raw=query,
        semantic_query=semantic.strip() or query.strip(),
        keywords=keywords,
        date_label=date_label,
        date_start=start,
        date_end=end,
        source_type=source_type,
        source_hints=[h for h in hints if h != source_type],
        visual_attributes=colours,
    )


def parse_query(query: str, now: datetime | None = None) -> ParsedQuery:
    return parse_with_rules(query, now)


if __name__ == "__main__":
    import sys

    print(json.dumps(parse_query(" ".join(sys.argv[1:])).to_dict(), indent=2))
