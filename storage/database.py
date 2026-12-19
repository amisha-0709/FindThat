"""SQLite metadata store: the source of truth for every indexed item.

The vector store only holds ids and vectors; everything shown on a result card
(title, preview, source, date, location, original reference) comes from here.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from storage.models import SOURCE_TYPES, Item, parse_timestamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    visual_attributes TEXT NOT NULL DEFAULT '[]',
    timestamp TEXT NOT NULL,
    original_reference TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    parent_id TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL DEFAULT 0  -- timestamp as epoch seconds, for date filters
);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source_type);
CREATE INDEX IF NOT EXISTS idx_items_parent ON items(parent_id);
CREATE INDEX IF NOT EXISTS idx_items_reference ON items(original_reference);
CREATE INDEX IF NOT EXISTS idx_items_ts ON items(ts);
-- Keyword index. prefix= makes "langg*" (search-as-you-type) a cheap lookup.
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    id UNINDEXED, title, body, tags, ref,
    tokenize = 'unicode61 remove_diacritics 2', prefix = '2 3'
);
-- Light knowledge graph: items linked through shared entities
-- (technologies, sites, tags, colours, names). See storage/entities.py.
CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,   -- lower case, used for matching
    label TEXT NOT NULL,         -- as shown to the user
    kind TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS item_entities (
    item_id TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    PRIMARY KEY (item_id, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_item_entities_entity ON item_entities(entity_id);
-- Cloud vision replies by image hash, so an image is never sent twice.
CREATE TABLE IF NOT EXISTS vision_cache (
    hash TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

COLUMNS = (
    "id", "source_type", "title", "content", "description", "tags",
    "visual_attributes", "timestamp", "original_reference", "location", "parent_id", "ts",
)
# bm25 weights for items_fts columns (id, title, body, tags, ref).
BM25_WEIGHTS = (0.0, 5.0, 1.0, 2.0, 1.5)
_BATCH = 500  # stay well under SQLite's limit on ? parameters


def _batches(values: list[str]) -> Iterable[list[str]]:
    for start in range(0, len(values), _BATCH):
        yield values[start:start + _BATCH]


class Database:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # The background watcher and the app use one connection from different
        # threads; the lock keeps their writes from interleaving.
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            if self.path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA mmap_size=268435456")  # 256 MB, read via the page cache
            self.conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, much faster commits
            self.conn.execute("PRAGMA temp_store=MEMORY")
            self.conn.executescript(SCHEMA)

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # --- items -----------------------------------------------------------

    def upsert(self, items: Iterable[Item],
               entities: dict[str, list[tuple[str, str]]] | None = None) -> int:
        """Store items, their keyword index rows and (optionally) their entities
        in one transaction. `entities` maps item id -> [(label, kind)]."""
        items = list(items)
        if not items:
            return 0
        rows = [
            (
                it.id, it.source_type, it.title, it.content or "", it.description or "",
                json.dumps(list(it.tags), ensure_ascii=False),
                json.dumps(list(it.visual_attributes), ensure_ascii=False),
                it.timestamp, it.original_reference or "", it.location or "", it.parent_id or "",
                _epoch(it.timestamp),
            )
            for it in items
        ]
        fts = [
            (
                it.id, it.title,
                "\n".join(p for p in (it.description, it.content) if p),
                " ".join([*it.tags, *it.visual_attributes]),
                it.original_reference if it.source_type in ("history", "bookmark") else "",
            )
            for it in items
        ]
        ids = [it.id for it in items]
        placeholders = ",".join("?" * len(COLUMNS))
        with self.lock, self.conn:
            self.conn.executemany(
                f"INSERT OR REPLACE INTO items ({','.join(COLUMNS)}) VALUES ({placeholders})",
                rows,
            )
            self._delete_side_rows(ids)
            self.conn.executemany(
                "INSERT INTO items_fts (id, title, body, tags, ref) VALUES (?, ?, ?, ?, ?)", fts
            )
            if entities:
                self._link_entities(entities)
        return len(rows)

    def _delete_side_rows(self, ids: list[str]) -> None:
        for chunk in _batches(ids):
            marks = ",".join("?" * len(chunk))
            self.conn.execute(f"DELETE FROM items_fts WHERE id IN ({marks})", chunk)
            self.conn.execute(f"DELETE FROM item_entities WHERE item_id IN ({marks})", chunk)

    def _link_entities(self, entities: dict[str, list[tuple[str, str]]]) -> None:
        for item_id, found in entities.items():
            for label, kind in found:
                name = label.lower()
                self.conn.execute(
                    "INSERT OR IGNORE INTO entities (name, label, kind) VALUES (?, ?, ?)",
                    (name, label, kind),
                )
                self.conn.execute(
                    "INSERT OR IGNORE INTO item_entities (item_id, entity_id) "
                    "SELECT ?, id FROM entities WHERE name = ?",
                    (item_id, name),
                )

    # --- search ----------------------------------------------------------

    def filter_ids(self, source_types: Iterable[str] | None = None,
                   since: float | None = None, until: float | None = None) -> set[str] | None:
        """Ids passing the source and date filters, or None when there is no filter."""
        where, args = _filters(source_types, since, until)
        if not where:
            return None
        with self.lock:
            return {r[0] for r in self.conn.execute(f"SELECT id FROM items i WHERE {where}", args)}

    def recent(self, k: int = 50, *, source_types: Iterable[str] | None = None,
               since: float | None = None, until: float | None = None) -> list[str]:
        """Newest ids passing the filters (for queries that are only filters)."""
        where, args = _filters(source_types, since, until)
        sql = f"SELECT id FROM items i {'WHERE ' + where if where else ''} ORDER BY i.ts DESC LIMIT ?"
        with self.lock:
            return [r[0] for r in self.conn.execute(sql, [*args, k])]

    def keyword(self, terms: list[str], k: int = 100, *, prefix_last: bool = False,
                source_types: Iterable[str] | None = None,
                since: float | None = None, until: float | None = None) -> dict[str, float]:
        """BM25 keyword search: id -> score (higher is better), best first.
        Any term may match; items matching more and rarer terms rank higher."""
        match = fts_query(terms, prefix_last=prefix_last)
        if not match:
            return {}
        where, args = _filters(source_types, since, until)
        weights = ", ".join(str(w) for w in BM25_WEIGHTS)
        sql = (f"SELECT f.id, bm25(items_fts, {weights}) AS s FROM items_fts f "
               f"JOIN items i ON i.id = f.id WHERE items_fts MATCH ?"
               f"{' AND ' + where if where else ''} ORDER BY s LIMIT ?")
        with self.lock:
            try:
                rows = self.conn.execute(sql, [match, *args, k]).fetchall()
            except sqlite3.OperationalError:  # a query FTS5 can't parse: no keyword hits
                return {}
        return {r[0]: -float(r[1]) for r in rows}

    def entities_named(self, names: Iterable[str]) -> dict[str, str]:
        """Which of `names` (any case) are known entities: name -> label."""
        wanted = list(dict.fromkeys(n.lower() for n in names if n))
        out: dict[str, str] = {}
        with self.lock:
            for chunk in _batches(wanted):
                sql = f"SELECT name, label FROM entities WHERE name IN ({','.join('?' * len(chunk))})"
                out.update({r[0]: r[1] for r in self.conn.execute(sql, chunk)})
        return out

    def entity_items(self, names: Iterable[str], k: int = 200, *,
                     source_types: Iterable[str] | None = None,
                     since: float | None = None, until: float | None = None,
                     max_share: float = 0.02, min_cap: int = 25,
                     ) -> dict[str, list[str]]:
        """Items linked to any of the named entities: id -> labels matched,
        items linked to more of them first.

        An entity linked to a large share of everything ("Design", or "Python"
        for a Python developer) says little about which item is wanted, so
        entities on more than max(min_cap, max_share x items) items are ignored;
        keyword search still matches those words.
        """
        wanted = list(dict.fromkeys(n.lower() for n in names if n))
        if not wanted:
            return {}
        cap = max(min_cap, int(max_share * self.count()))
        with self.lock:
            rows = self.conn.execute(
                f"SELECT e.id, COUNT(*) FROM entities e JOIN item_entities ie ON ie.entity_id = e.id "
                f"WHERE e.name IN ({','.join('?' * len(wanted))}) GROUP BY e.id", wanted
            ).fetchall()
        entity_ids = [r[0] for r in rows if r[1] <= cap]
        if not entity_ids:
            return {}
        where, args = _filters(source_types, since, until)
        sql = (f"SELECT ie.item_id, group_concat(e.label, char(31)) AS labels, COUNT(*) AS n "
               f"FROM entities e JOIN item_entities ie ON ie.entity_id = e.id "
               f"JOIN items i ON i.id = ie.item_id "
               f"WHERE e.id IN ({','.join('?' * len(entity_ids))})"
               f"{' AND ' + where if where else ''} "
               f"GROUP BY ie.item_id ORDER BY n DESC, i.ts DESC LIMIT ?")
        with self.lock:
            rows = self.conn.execute(sql, [*entity_ids, *args, k]).fetchall()
        return {r[0]: r[1].split("\x1f") for r in rows}

    def entities_of(self, item_ids: Iterable[str]) -> dict[str, list[str]]:
        """item id -> labels of its entities."""
        out: dict[str, list[str]] = {}
        with self.lock:
            for chunk in _batches(list(dict.fromkeys(item_ids))):
                sql = ("SELECT ie.item_id, e.label FROM item_entities ie JOIN entities e "
                       f"ON e.id = ie.entity_id WHERE ie.item_id IN ({','.join('?' * len(chunk))})")
                for row in self.conn.execute(sql, chunk):
                    out.setdefault(row[0], []).append(row[1])
        return out

    # --- vision cache ------------------------------------------------------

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
        out: dict[str, Item] = {}
        with self.lock:
            for chunk in _batches(list(dict.fromkeys(ids))):
                query = f"SELECT * FROM items WHERE id IN ({','.join('?' * len(chunk))})"
                for row in self.conn.execute(query, chunk):
                    out[row["id"]] = _row_to_item(row)
        return out

    def all(self, source_type: str | None = None) -> list[Item]:
        query, args = "SELECT * FROM items", ()
        if source_type:
            query, args = query + " WHERE source_type = ?", (source_type,)
        with self.lock:
            rows = self.conn.execute(query + " ORDER BY timestamp DESC", args).fetchall()
        return [_row_to_item(r) for r in rows]

    def all_ids(self) -> set[str]:
        with self.lock:
            return {r[0] for r in self.conn.execute("SELECT id FROM items")}

    def ids_for_parents(self, parent_ids: Iterable[str]) -> dict[str, set[str]]:
        """parent_id -> ids of the chunks stored under it."""
        out: dict[str, set[str]] = {}
        parents = [p for p in dict.fromkeys(parent_ids) if p]
        with self.lock:
            for chunk in _batches(parents):
                query = (f"SELECT id, parent_id FROM items "
                         f"WHERE parent_id IN ({','.join('?' * len(chunk))})")
                for row in self.conn.execute(query, chunk):
                    out.setdefault(row["parent_id"], set()).add(row["id"])
        return out

    def related_ids(self, item_id: str) -> list[str]:
        """The item plus every chunk of the same document (same parent_id)."""
        item = self.get(item_id)
        if item is None:
            return []
        if not item.parent_id:
            return [item_id]
        ids = self.ids_for_parents([item.parent_id]).get(item.parent_id, set())
        return sorted(ids | {item_id})

    def ids_matching_reference(self, pattern: str) -> list[str]:
        """Ids whose original_reference contains `pattern` (case-insensitive)."""
        like = "%" + pattern.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self.lock:
            rows = self.conn.execute(
                "SELECT id FROM items WHERE lower(original_reference) LIKE ? ESCAPE '\\'", (like,)
            ).fetchall()
        return [r[0] for r in rows]

    def delete(self, ids: Iterable[str]) -> int:
        removed = 0
        with self.lock, self.conn:
            for chunk in _batches(list(dict.fromkeys(ids))):
                cur = self.conn.execute(
                    f"DELETE FROM items WHERE id IN ({','.join('?' * len(chunk))})", chunk
                )
                removed += cur.rowcount
                self._delete_side_rows(chunk)
        return removed

    def clear(self) -> None:
        """Delete every item. The vision cache is kept: it only saves cloud calls."""
        with self.lock, self.conn:
            for table in ("items", "items_fts", "item_entities", "entities"):
                self.conn.execute(f"DELETE FROM {table}")

    def count(self) -> int:
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]

    def counts(self) -> dict[str, int]:
        """Items per source for the home screen; a multi-chunk document counts once."""
        counter: Counter[str] = Counter()
        with self.lock:
            for row in self.conn.execute(
                "SELECT source_type, COUNT(DISTINCT CASE WHEN parent_id != '' "
                "THEN parent_id ELSE id END) AS n FROM items GROUP BY source_type"
            ):
                counter[row["source_type"]] = row["n"]
        return {s: counter.get(s, 0) for s in SOURCE_TYPES}

    # --- settings --------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.lock:
            row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )


_FTS_TOKEN = re.compile(r"\w+", re.UNICODE)


def fts_query(terms: Iterable[str], prefix_last: bool = False) -> str:
    """Turn free words into a safe FTS5 query: every word quoted, joined by OR."""
    words: list[str] = []
    for term in terms:
        words.extend(_FTS_TOKEN.findall(term.lower()))
    words = list(dict.fromkeys(words))
    if not words:
        return ""
    parts = [f'"{w}"' for w in words]
    if prefix_last and len(words[-1]) >= 2:
        parts[-1] += "*"
    return " OR ".join(parts)


def _filters(source_types: Iterable[str] | None, since: float | None,
             until: float | None) -> tuple[str, list]:
    """SQL (on alias i) and arguments for the source and date filters."""
    clauses: list[str] = []
    args: list = []
    sources = [s for s in (source_types or []) if s]
    if sources:
        clauses.append(f"i.source_type IN ({','.join('?' * len(sources))})")
        args.extend(sources)
    if since is not None:
        clauses.append("i.ts >= ?")
        args.append(since)
    if until is not None:
        clauses.append("i.ts < ?")
        args.append(until)
    return " AND ".join(clauses), args


def _epoch(timestamp: str) -> float:
    try:
        return parse_timestamp(timestamp).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return 0.0


def _row_to_item(row: sqlite3.Row) -> Item:
    data = dict(row)
    data["tags"] = json.loads(data.get("tags") or "[]")
    data["visual_attributes"] = json.loads(data.get("visual_attributes") or "[]")
    data.pop("ts", None)
    return Item.from_dict(data)
