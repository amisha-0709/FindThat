"""SQLite metadata store: the source of truth for every indexed item."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Iterable

from storage.models import SOURCE_TYPES, Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT,
    description TEXT,
    tags TEXT,
    visual_attributes TEXT,
    timestamp TEXT NOT NULL,
    original_reference TEXT,
    location TEXT,
    parent_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source_type);
CREATE INDEX IF NOT EXISTS idx_items_parent ON items(parent_id);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_COLUMNS = (
    "id", "source_type", "title", "content", "description", "tags",
    "visual_attributes", "timestamp", "original_reference", "location", "parent_id",
)


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    # --- items -----------------------------------------------------------
    def upsert(self, items: Iterable[Item]) -> int:
        rows = [
            (
                it.id, it.source_type, it.title, it.content, it.description,
                json.dumps(it.tags), json.dumps(it.visual_attributes),
                it.timestamp, it.original_reference, it.location, it.parent_id,
            )
            for it in items
        ]
        placeholders = ",".join("?" * len(_COLUMNS))
        with self.conn:
            self.conn.executemany(
                f"INSERT OR REPLACE INTO items ({','.join(_COLUMNS)}) VALUES ({placeholders})",
                rows,
            )
        return len(rows)

    def get(self, item_id: str) -> Item | None:
        row = self.conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_item(row) if row else None

    def get_many(self, ids: Iterable[str]) -> dict[str, Item]:
        ids = list(ids)
        if not ids:
            return {}
        out: dict[str, Item] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            q = f"SELECT * FROM items WHERE id IN ({','.join('?' * len(chunk))})"
            for row in self.conn.execute(q, chunk):
                out[row["id"]] = _row_to_item(row)
        return out

    def all(self) -> list[Item]:
        return [_row_to_item(r) for r in self.conn.execute("SELECT * FROM items")]

    def ids_with_reference(self, reference: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT id FROM items WHERE original_reference = ?", (reference,)
        ).fetchall()
        return [r["id"] for r in rows]

    def related_ids(self, item_id: str) -> list[str]:
        """The item plus every chunk that shares its parent document."""
        item = self.get(item_id)
        if item is None:
            return []
        if not item.parent_id:
            return [item_id]
        rows = self.conn.execute(
            "SELECT id FROM items WHERE parent_id = ?", (item.parent_id,)
        ).fetchall()
        return [r["id"] for r in rows] or [item_id]

    def delete(self, ids: Iterable[str]) -> int:
        ids = list(ids)
        if not ids:
            return 0
        removed = 0
        with self.conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                cur = self.conn.execute(
                    f"DELETE FROM items WHERE id IN ({','.join('?' * len(chunk))})", chunk
                )
                removed += cur.rowcount
        return removed

    def clear(self) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM items")

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    def counts(self) -> dict[str, int]:
        """Items per source; a multi-chunk document counts once."""
        counter: Counter[str] = Counter()
        for row in self.conn.execute(
            "SELECT source_type, COUNT(DISTINCT CASE WHEN parent_id != '' THEN parent_id ELSE id END) AS n "
            "FROM items GROUP BY source_type"
        ):
            counter[row["source_type"]] = row["n"]
        return {s: counter.get(s, 0) for s in SOURCE_TYPES}

    # --- settings --------------------------------------------------------
    def get_setting(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(value)),
            )


def _row_to_item(row: sqlite3.Row) -> Item:
    data = dict(row)
    data["tags"] = json.loads(data.get("tags") or "[]")
    data["visual_attributes"] = json.loads(data.get("visual_attributes") or "[]")
    for key in ("content", "description", "original_reference", "location", "parent_id"):
        data[key] = data.get(key) or ""
    return Item.from_dict(data)
