"""Read filters out of a plain-language query, with rules (no model call).

    parse("AI internship screenshot I saw last week mentioning Python")
    -> text="AI internship mentioning Python", source_types=["screenshot"],
       since=<Monday of last week>, until=<Monday of this week>,
       terms=["ai", "internship", "python"], time_label="last week"

Rules run in well under a millisecond, so every search can use them. Words that
only set a filter ("screenshot", "last week") are taken out of the text that
is matched, because the items themselves rarely contain those words.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

# Words that name a source. "site"/"website" could be history or a bookmark.
SOURCE_WORDS: dict[str, tuple[str, ...]] = {
    "screenshot": ("screenshot",), "screenshots": ("screenshot",),
    "screen shot": ("screenshot",), "screengrab": ("screenshot",),
    "picture": ("screenshot",),
    "pic": ("screenshot",), "photo": ("screenshot",),
    "pdf": ("file",), "pdfs": ("file",), "docx": ("file",), "doc": ("file",),
    "document": ("file",), "documents": ("file",), "file": ("file",), "files": ("file",),
    "txt": ("file",), "word doc": ("file",),
    "bookmark": ("bookmark",), "bookmarks": ("bookmark",), "bookmarked": ("bookmark",),
    "history": ("history",), "visited": ("history",), "browsed": ("history",),
    "website": ("history", "bookmark"), "websites": ("history", "bookmark"),
    "site": ("history", "bookmark"), "webpage": ("history", "bookmark"),
    "web page": ("history", "bookmark"), "article": ("history", "bookmark"),
}

# Filler that says nothing about the item. Kept out of keyword terms only:
# the semantic text keeps everything except filter words.
STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with",
    "about", "from", "into", "that", "this", "these", "those", "it", "its", "is", "was",
    "were", "be", "been", "i", "me", "my", "we", "our", "you", "your", "find", "show",
    "search", "get", "where", "what", "which", "who", "when", "how", "did", "do",
    "saw", "seen", "see", "looked", "read", "had", "have", "some", "something", "thing",
    "one", "mentioning", "mentioned", "mentions", "talking", "said", "says", "there",
    "remember", "think", "like", "please", "can", "could", "any", "all", "ago",
}

_WEEKDAYS = {name.lower(): i for i, name in enumerate(calendar.day_name)}
_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
# Months only count after "in"/"during"/"from", so "may" the verb is safe.
_WORD = re.compile(r"[\w₹$.+#&'-]+")
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "a": 1, "an": 1, "few": 3, "couple": 2}


@dataclass
class ParsedQuery:
    raw: str
    text: str                       # for semantic matching: the query minus filter words
    terms: list[str]                # for keyword and entity matching
    source_types: list[str] = field(default_factory=list)
    since: datetime | None = None
    until: datetime | None = None   # exclusive
    time_label: str = ""            # the phrase that set the dates, for "why" text

    @property
    def has_filters(self) -> bool:
        return bool(self.source_types or self.since or self.until)


def _day(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1)


def _add_months(dt: datetime, months: int) -> datetime:
    total = dt.year * 12 + dt.month - 1 + months
    return datetime(total // 12, total % 12 + 1, 1)


def _time_rules(now: datetime) -> list[tuple[re.Pattern[str], callable]]:
    today = _day(now)
    week_start = today - timedelta(days=today.weekday())
    month_start = _month_start(today.year, today.month)

    def n_of(token: str) -> int:
        return int(token) if token.isdigit() else _NUMBERS.get(token, 1)

    def weekday(name: str, last: bool) -> tuple[datetime, datetime]:
        target = _WEEKDAYS[name]
        back = (today.weekday() - target) % 7
        if back == 0 and last:
            back = 7
        day = today - timedelta(days=back)
        return day, day + timedelta(days=1)

    def month(name: str) -> tuple[datetime, datetime]:
        m = _MONTHS[name]
        year = today.year if m <= today.month else today.year - 1  # most recent such month
        start = _month_start(year, m)
        return start, _add_months(start, 1)

    num = r"(\d+|one|two|three|four|five|six|seven|a|an|few|couple)"
    return [
        (re.compile(r"\btoday\b|\bthis morning\b|\bearlier today\b|\btonight\b"),
         lambda m: (today, today + timedelta(days=1))),
        (re.compile(r"\byesterday\b|\blast night\b"),
         lambda m: (today - timedelta(days=1), today)),
        (re.compile(r"\bday before yesterday\b"),
         lambda m: (today - timedelta(days=2), today - timedelta(days=1))),
        (re.compile(rf"\b(?:in the )?(?:last|past) (?:a )?{num}? ?(?:of )?days?\b"),
         lambda m: (today - timedelta(days=n_of(m.group(1) or "1")), now + timedelta(seconds=1))),
        (re.compile(rf"\b{num} days? ago\b"),
         lambda m: (today - timedelta(days=n_of(m.group(1))), today - timedelta(days=n_of(m.group(1)) - 1))),
        (re.compile(rf"\b{num} weeks? ago\b"),
         lambda m: (week_start - timedelta(weeks=n_of(m.group(1))),
                    week_start - timedelta(weeks=n_of(m.group(1)) - 1))),
        (re.compile(rf"\b(?:in the )?(?:last|past) {num} weeks\b"),
         lambda m: (today - timedelta(weeks=n_of(m.group(1))), now + timedelta(seconds=1))),
        (re.compile(r"\bthis week\b"), lambda m: (week_start, now + timedelta(seconds=1))),
        (re.compile(r"\b(?:in )?the (?:last|past) week\b|\bpast week\b"),
         lambda m: (today - timedelta(days=7), now + timedelta(seconds=1))),
        # Memory is fuzzy: "last week" also covers the days since then.
        (re.compile(r"\blast week\b|\bprevious week\b"),
         lambda m: (week_start - timedelta(weeks=1), now + timedelta(seconds=1))),
        (re.compile(r"\bthis month\b"), lambda m: (month_start, now + timedelta(seconds=1))),
        (re.compile(r"\blast month\b|\bprevious month\b"),
         lambda m: (_add_months(month_start, -1), now + timedelta(seconds=1))),
        (re.compile(r"\bthis year\b"), lambda m: (datetime(today.year, 1, 1), now + timedelta(seconds=1))),
        (re.compile(r"\blast year\b"), lambda m: (datetime(today.year - 1, 1, 1), datetime(today.year, 1, 1))),
        (re.compile(r"\b(last|on|this past)? ?(" + "|".join(_WEEKDAYS) + r")\b"),
         lambda m: weekday(m.group(2), last=bool(m.group(1) and m.group(1) != "on"))),
        (re.compile(r"\b(?:in|during|from|back in) (" + "|".join(sorted(
            _MONTHS, key=len, reverse=True)) + r")\b"),
         lambda m: month(m.group(1))),
    ]


def parse(query: str, now: datetime | None = None) -> ParsedQuery:
    now = now or datetime.now()
    low = " " + " ".join(query.lower().split()) + " "

    since = until = None
    time_label = ""
    for pattern, span in _time_rules(now):
        match = pattern.search(low)
        if not match:
            continue
        try:
            since, until = span(match)
        except KeyError:
            continue
        time_label = match.group(0).strip()
        low = low[:match.start()] + " " + low[match.end():]
        break

    sources: list[str] = []
    for phrase in sorted(SOURCE_WORDS, key=len, reverse=True):  # "screen shot" before "shot"
        pattern = re.compile(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])")
        if pattern.search(low):
            for s in SOURCE_WORDS[phrase]:
                if s not in sources:
                    sources.append(s)
            low = pattern.sub(" ", low)

    text = " ".join(low.split())
    terms = [w.strip(".'") for w in _WORD.findall(text)]
    terms = [w for w in terms if w and w not in STOPWORDS]
    if not terms:  # the query was only filters ("screenshots from yesterday")
        text = ""
    return ParsedQuery(raw=query, text=text, terms=list(dict.fromkeys(terms)),
                       source_types=sources, since=since, until=until, time_label=time_label)

