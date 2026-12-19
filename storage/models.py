"""The common item format every source is converted into (spec, Module D)."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

SOURCE_TYPES = ("screenshot", "file", "history", "bookmark")

SOURCE_LABELS = {
    "screenshot": "Screenshot",
    "file": "Document",
    "history": "Browser history",
    "bookmark": "Bookmark",
}


def new_id(prefix: str = "item") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class Item:
    source_type: str
    title: str
    content: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    visual_attributes: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    original_reference: str = ""
    # Where inside the original the content sits, e.g. "page 3" for a document chunk.
    location: str = ""
    # Several chunks of one document share a parent_id so results can be grouped.
    parent_id: str = ""
    id: str = field(default_factory=new_id)

    def __post_init__(self) -> None:
        if self.source_type not in SOURCE_TYPES:
            raise ValueError(f"unknown source_type {self.source_type!r}")

    @property
    def dt(self) -> datetime:
        return parse_timestamp(self.timestamp)

    def search_text(self) -> str:
        """All text that semantic and keyword search look at."""
        parts = [
            self.title,
            self.description,
            self.content,
            " ".join(self.tags),
            " ".join(self.visual_attributes),
            self.original_reference if self.source_type in ("history", "bookmark") else "",
        ]
        return "\n".join(p for p in parts if p)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Item":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


def parse_timestamp(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    # Everything is compared in naive local time.
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt
