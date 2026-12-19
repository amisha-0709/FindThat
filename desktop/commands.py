"""Tells an action ("open the second one") apart from a search.

Only a whole utterance that is clearly an action counts as one. Everything else
is a search, so "that open source screenshot tool" is never swallowed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    action: str  # open | filter | hide | settings | clear
    value: int | str | None = None  # result index (0-based, -1 = last) or source


_ORDINALS = {
    "first": 0, "1st": 0, "one": 0, "1": 0, "top": 0,
    "second": 1, "2nd": 1, "two": 1, "2": 1,
    "third": 2, "3rd": 2, "three": 2, "3": 2,
    "fourth": 3, "4th": 3, "four": 3, "4": 3,
    "fifth": 4, "5th": 4, "five": 4, "5": 4,
    "last": -1,
}
_SOURCES = {
    "screenshots": "screenshot", "files": "file", "documents": "file",
    "history": "history", "bookmarks": "bookmark",
}
_NTH = "|".join(_ORDINALS)

_OPEN = re.compile(rf"open(?: (?:it|that|this))?|open(?: the)?(?: (?:number|result))? ({_NTH})(?: (?:one|result))?")
_FILTER = re.compile(rf"(?:(?:show|search)(?: me)? )?only(?: (?:my|the))? ({'|'.join(_SOURCES)})"
                     rf"|(?:show|search)(?: me)? ({'|'.join(_SOURCES)}) only")
_ALL = re.compile(r"(?:show|search) (?:everything|all sources|all)|all sources")
_HIDE = re.compile(r"close|hide|dismiss|never ?mind|go away|close (?:find ?that|the window)")
_SETTINGS = re.compile(r"(?:open )?settings")
_CLEAR = re.compile(r"clear(?: (?:the )?search)?|start over|new search")


# Every way of typing a command, to tell when a half-typed one is on screen.
_PHRASES = [
    "open it", "open that", "open this", "open settings", "settings", "close", "hide", "dismiss",
    "clear search", "clear the search", "start over", "new search", "never mind", "go away",
    "show everything", "show all sources", "search everything", "all sources",
    *(f"{verb} {nth}{tail}" for verb in ("open", "open the", "open number", "open result")
      for nth in _ORDINALS for tail in (" one", " result")),
    *(f"{lead} {source}" for lead in ("only", "show only", "show me only", "search only")
      for source in _SOURCES),
    *(f"{verb} {source} only" for verb in ("show", "search") for source in _SOURCES),
]


def could_become_command(text: str) -> bool:
    """True while typed text may still turn into a command. The window holds
    its results meanwhile, so "open the second one" refers to what you see."""
    said = " ".join(text.lower().split())
    return bool(said) and (parse_command(said) is not None
                           or any(p.startswith(said) for p in _PHRASES))


def normalise(text: str) -> str:
    """Lower case without the punctuation and politeness speech-to-text adds."""
    text = " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())
    text = re.sub(r"^(?:hey |ok |okay )?(?:find ?that )?(?:please )?", "", text)
    return re.sub(r" please$", "", text)


def parse_command(text: str) -> Command | None:
    said = normalise(text)
    if m := _OPEN.fullmatch(said):
        return Command("open", _ORDINALS[m.group(1)] if m.group(1) else None)
    if m := _FILTER.fullmatch(said):
        return Command("filter", _SOURCES[m.group(1) or m.group(2)])
    if _ALL.fullmatch(said):
        return Command("filter", None)
    if _HIDE.fullmatch(said):
        return Command("hide")
    if _SETTINGS.fullmatch(said):
        return Command("settings")
    if _CLEAR.fullmatch(said):
        return Command("clear")
    return None
