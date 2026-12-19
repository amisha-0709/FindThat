"""SQLite metadata store: the source of truth for every indexed item.

Besides the items it keeps, in the same file and the same transactions:

* `items_fts`, an FTS5 keyword index over each item's search text, so keyword
  candidates come from an index lookup instead of a scan of every item;
* `entities` / `item_entities`, a light knowledge graph that links items
  through the technologies, sites, names, tags and colours they mention
  (see storage/entities.py);
* `vision_cache`, cloud vision replies by image hash (see search/enrich.py).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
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
-- prefix= makes word-start lookups ("intern*") cheap.
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    id UNINDEXED, body, tokenize = 'unicode61 remove_diacritics 2', prefix = '3 5'
);
CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,   -- lower case, for matching
    label TEXT NOT NULL,         -- as shown to the user
    kind TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS item_entities (
    item_id TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    PRIMARY KEY (item_id, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_item_entities_entity ON item_entities(entity_id);
CREATE TABLE IF NOT EXISTS vision_cache (
    hash TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
_BATCH = 500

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
        # The watcher thread writes while the app reads through this one connection.
        self.lock = threading.RLock()
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA mmap_size=268435456")
        self.conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, much faster commits
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.executescript(SCHEMA)
        self._backfill_keyword_index()

    def _backfill_keyword_index(self) -> None:
        """Databases made before the keyword index existed get it filled once."""
        with self.lock:
            missing = self.conn.execute(
                "SELECT COUNT(*) FROM items WHERE id NOT IN (SELECT id FROM items_fts)"
            ).fetchone()[0]
            if missing:
                self._index_text(self.all())

    # --- items -----------------------------------------------------------
    def upsert(self, items: Iterable[Item],
               entities: dict[str, list[tuple[str, str]]] | None = None) -> int:
        """Store items with their keyword index rows and (optionally) their
        entities, in one transaction. `entities`: item id -> [(label, kind)]."""
        items = list(items)
        rows = [
            (
                it.id, it.source_type, it.title, it.content, it.description,
                json.dumps(it.tags), json.dumps(it.visual_attributes),
                it.timestamp, it.original_reference, it.location, it.parent_id,
            )
            for it in items
        ]
        placeholders = ",".join("?" * len(_COLUMNS))
        with self.lock, self.conn:
            self.conn.executemany(
                f"INSERT OR REPLACE INTO items ({','.join(_COLUMNS)}) VALUES ({placeholders})",
                rows,
            )
            self._index_text(items)
            if entities:
                self._link_entities(entities)
        return len(rows)

    def _index_text(self, items: list[Item]) -> None:
        ids = [it.id for it in items]
        self._delete_side_rows(ids)
        self.conn.executemany("INSERT INTO items_fts (id, body) VALUES (?, ?)",
                              [(it.id, it.search_text()) for it in items])

    def _delete_side_rows(self, ids: list[str]) -> None:
        for start in range(0, len(ids), _BATCH):
            chunk = ids[start:start + _BATCH]
            marks = ",".join("?" * len(chunk))
            self.conn.execute(f"DELETE FROM items_fts WHERE id IN ({marks})", chunk)
            self.conn.execute(f"DELETE FROM item_entities WHERE item_id IN ({marks})", chunk)

    def _link_entities(self, entities: dict[str, list[tuple[str, str]]]) -> None:
        for item_id, found in entities.items():
            for label, kind in found:
                name = label.lower()
                self.conn.execute(
                    "INSERT OR IGNORE INTO entities (name, label, kind) VALUES (?, ?, ?)",
                    (name, label, kind))
                self.conn.execute(
                    "INSERT OR IGNORE INTO item_entities (item_id, entity_id) "
                    "SELECT ?, id FROM entities WHERE name = ?", (item_id, name))

    # --- keyword index -----------------------------------------------------
    def keyword_candidates(self, keywords: list[str], source_type: str | None = None,
                           limit: int = 500, since: str | None = None,
                           until: str | None = None) -> list[str]:
        """Ids of items that may contain any keyword, best BM25 match first.

        A superset of what search.ranking.keyword_hits accepts (same light
        stemming: a long word matches by its start), so exact scoring can run
        on these candidates only instead of on every item. `since`/`until`
        (ISO timestamps) keep a remembered date window from being crowded out
        by better keyword matches outside it.
        """
        match = " OR ".join(f"({t})" for t in map(fts_term, keywords) if t)
        if not match:
            return []
        where, args = "", [match]
        if source_type:
            where += " AND i.source_type = ?"
            args.append(source_type)
        if since:  # timestamps are naive local ISO strings, so text order is time order
            where += " AND i.timestamp >= ?"
            args.append(since)
        if until:
            where += " AND i.timestamp <= ?"
            args.append(until)
        args.append(limit)
        with self.lock:
            try:
                rows = self.conn.execute(
                    "SELECT f.id FROM items_fts f JOIN items i ON i.id = f.id "
                    f"WHERE items_fts MATCH ?{where} ORDER BY bm25(items_fts) LIMIT ?", args
                ).fetchall()
            except sqlite3.OperationalError:  # a term FTS5 can't parse: no keyword hits
                return []
        return [r[0] for r in rows]

    def keyword_doc_count(self, keyword: str) -> int:
        """How many items may contain `keyword` (for rare-word weighting)."""
        term = fts_term(keyword)
        if not term:
            return 0
        with self.lock:
            try:
                return self.conn.execute(
                    "SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH ?", (term,)
                ).fetchone()[0]
            except sqlite3.OperationalError:
                return 0

    # --- entity links ------------------------------------------------------
    def entities_named(self, names: Iterable[str]) -> dict[str, str]:
        """Which of `names` (any case) are known entities: name -> label."""
        wanted = list(dict.fromkeys(n.lower() for n in names if n))
        out: dict[str, str] = {}
        with self.lock:
            for start in range(0, len(wanted), _BATCH):
                chunk = wanted[start:start + _BATCH]
                sql = f"SELECT name, label FROM entities WHERE name IN ({','.join('?' * len(chunk))})"
                out.update({r[0]: r[1] for r in self.conn.execute(sql, chunk)})
        return out

    def entity_items(self, names: Iterable[str], source_type: str | None = None, limit: int = 200,
                     max_share: float = 0.02, min_cap: int = 25) -> dict[str, list[str]]:
        """Items linked to any named entity: id -> labels matched, most links first.

        An entity on a large share of everything ("Design", or "Python" for a
        Python developer) says little about which item is meant, so entities on
        more than max(min_cap, max_share x items) items are skipped; keyword
        search still matches those words.
        """
        wanted = list(dict.fromkeys(n.lower() for n in names if n))
        if not wanted:
            return {}
        cap = max(min_cap, int(max_share * self.count()))
        with self.lock:
            rows = self.conn.execute(
                "SELECT e.id, COUNT(*) FROM entities e JOIN item_entities ie ON ie.entity_id = e.id "
                f"WHERE e.name IN ({','.join('?' * len(wanted))}) GROUP BY e.id", wanted
            ).fetchall()
            keep = [r[0] for r in rows if r[1] <= cap]
            if not keep:
                return {}
            where = " AND i.source_type = ?" if source_type else ""
            rows = self.conn.execute(
                "SELECT ie.item_id, group_concat(e.label, char(31)), COUNT(*) AS n "
                "FROM entities e JOIN item_entities ie ON ie.entity_id = e.id "
                "JOIN items i ON i.id = ie.item_id "
                f"WHERE e.id IN ({','.join('?' * len(keep))}){where} "
                "GROUP BY ie.item_id ORDER BY n DESC LIMIT ?",
                [*keep, *([source_type] if source_type else []), limit],
            ).fetchall()
        return {r[0]: r[1].split("\x1f") for r in rows}

    # --- vision cache --------------------------------------------------------
    def cached_vision(self, key: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT value FROM vision_cache WHERE hash = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def cache_vision(self, key: str, value: dict) -> None:
        with self.lock, self.conn:
            self.conn.execute("INSERT OR REPLACE INTO vision_cache (hash, value) VALUES (?, ?)",
                              (key, json.dumps(value, ensure_ascii=False)))

    def get(self, item_id: str) -> Item | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_item(row) if row else None

    def get_many(self, ids: Iterable[str]) -> dict[str, Item]:
        ids = list(ids)
        if not ids:
            return {}
        out: dict[str, Item] = {}
        with self.lock:
            for start in range(0, len(ids), _BATCH):
                chunk = ids[start:start + _BATCH]
                q = f"SELECT * FROM items WHERE id IN ({','.join('?' * len(chunk))})"
                for row in self.conn.execute(q, chunk):
                    out[row["id"]] = _row_to_item(row)
        return out

    def all(self) -> list[Item]:
        with self.lock:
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
        with self.lock, self.conn:
            for start in range(0, len(ids), _BATCH):
                chunk = ids[start:start + _BATCH]
                cur = self.conn.execute(
                    f"DELETE FROM items WHERE id IN ({','.join('?' * len(chunk))})", chunk
                )
                removed += cur.rowcount
            self._delete_side_rows(ids)
        return removed

    def clear(self) -> None:
        """Delete every item. The vision cache stays: it only saves cloud calls."""
        with self.lock, self.conn:
            for table in ("items", "items_fts", "item_entities", "entities"):
                self.conn.execute(f"DELETE FROM {table}")

    def count(self) -> int:
        with self.lock:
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
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(value)),
            )


_WORD = re.compile(r"\w+", re.UNICODE)


def fts_term(keyword: str) -> str:
    """An FTS5 expression matching at least every item that
    search.ranking.keyword_hits(keyword, ...) would accept."""
    kw = keyword.lower().replace(",", "")
    words = _WORD.findall(kw)
    if not words:
        return ""
    if len(words) > 1 or not kw.isalnum():  # phrase or symbols ("c++", "₹50000"): match the words
        return '"' + " ".join(words) + '"'
    if len(kw) >= 5:  # keyword_hits' light stemming matches by the word's start
        stem = kw[:-1] if kw.endswith("s") else kw
        return f'"{stem[:max(5, len(stem) - 2)]}"*'
    return f'"{kw}" OR "{kw}s"'


def _row_to_item(row: sqlite3.Row) -> Item:
    data = dict(row)
    data["tags"] = json.loads(data.get("tags") or "[]")
    data["visual_attributes"] = json.loads(data.get("visual_attributes") or "[]")
    for key in ("content", "description", "original_reference", "location", "parent_id"):
        data[key] = data.get(key) or ""
    return Item.from_dict(data)
