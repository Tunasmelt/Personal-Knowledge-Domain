"""SQLite store for fetched items, fetch attempts, cursors and claims."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .dedup import canonical_url, content_hash, is_near_duplicate
from .models import Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    work_id      TEXT PRIMARY KEY,
    source       TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    version      TEXT NOT NULL DEFAULT '',
    url          TEXT NOT NULL,
    canon_url    TEXT NOT NULL,
    hash         TEXT NOT NULL,
    title        TEXT NOT NULL,
    text         TEXT NOT NULL,
    topic        TEXT NOT NULL,
    published    TEXT,
    licence      TEXT,
    points       INTEGER,
    first_seen   TEXT NOT NULL,
    UNIQUE (source, source_id, version)
);
CREATE INDEX IF NOT EXISTS items_canon ON items(canon_url);
CREATE INDEX IF NOT EXISTS items_hash ON items(hash);
CREATE INDEX IF NOT EXISTS items_topic ON items(topic, first_seen);

CREATE TABLE IF NOT EXISTS fetch_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    query      TEXT NOT NULL,
    topic      TEXT NOT NULL,
    started    TEXT NOT NULL,
    ok         INTEGER NOT NULL,
    n_items    INTEGER NOT NULL DEFAULT 0,
    error      TEXT
);

CREATE TABLE IF NOT EXISTS cursors (
    source   TEXT NOT NULL,
    topic    TEXT NOT NULL,
    until    TEXT NOT NULL,
    PRIMARY KEY (source, topic)
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id      TEXT PRIMARY KEY,
    page          TEXT NOT NULL,
    claim         TEXT NOT NULL,
    evidence      TEXT NOT NULL,
    work_id       TEXT NOT NULL REFERENCES items(work_id),
    volatility    TEXT NOT NULL,
    stale_after   TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',   -- active | deprecated
    superseded_by TEXT,
    created       TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # -- items -------------------------------------------------------------
    def find_duplicate(self, item: Item) -> str | None:
        """Return the work_id of an existing item this one duplicates, checking layers in order."""
        row = self.db.execute(
            "SELECT work_id FROM items WHERE source=? AND source_id=? AND version=?",
            (item.source, item.source_id, item.version),
        ).fetchone()
        if row:
            return row["work_id"]
        row = self.db.execute("SELECT work_id FROM items WHERE canon_url=?", (canonical_url(item.url),)).fetchone()
        if row:
            return row["work_id"]
        row = self.db.execute("SELECT work_id FROM items WHERE hash=?", (content_hash(item.text),)).fetchone()
        if row:
            return row["work_id"]
        # Near-duplicate check, limited to recent items in the same topic to stay cheap.
        for r in self.db.execute(
            "SELECT work_id, text FROM items WHERE topic=? ORDER BY first_seen DESC LIMIT 500", (item.topic,)
        ):
            if is_near_duplicate(item.text, r["text"]):
                return r["work_id"]
        return None

    def add_item(self, item: Item) -> tuple[str, bool]:
        """Insert an item unless it duplicates one. Returns (work_id, inserted)."""
        dup = self.find_duplicate(item)
        if dup:
            item.work_id = dup
            return dup, False
        item.work_id = item.work_id or f"w_{uuid.uuid4().hex[:12]}"
        self.db.execute(
            """INSERT INTO items (work_id, source, source_id, version, url, canon_url, hash, title, text,
                                  topic, published, licence, points, first_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                item.work_id, item.source, item.source_id, item.version, item.url, canonical_url(item.url),
                content_hash(item.text), item.title, item.text, item.topic, item.published, item.licence,
                item.points, now_iso(),
            ),
        )
        self.db.commit()
        return item.work_id, True

    def get_item(self, work_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM items WHERE work_id=?", (work_id,)).fetchone()

    # -- fetch bookkeeping -------------------------------------------------
    def log_attempt(self, source: str, query: str, topic: str, started: str, ok: bool, n: int, error: str | None = None):
        self.db.execute(
            "INSERT INTO fetch_attempts (source, query, topic, started, ok, n_items, error) VALUES (?,?,?,?,?,?,?)",
            (source, query, topic, started, int(ok), n, error),
        )
        self.db.commit()

    def get_cursor(self, source: str, topic: str) -> str | None:
        row = self.db.execute("SELECT until FROM cursors WHERE source=? AND topic=?", (source, topic)).fetchone()
        return row["until"] if row else None

    def set_cursor(self, source: str, topic: str, until: str):
        self.db.execute(
            "INSERT INTO cursors (source, topic, until) VALUES (?,?,?) "
            "ON CONFLICT(source, topic) DO UPDATE SET until=excluded.until",
            (source, topic, until),
        )
        self.db.commit()

    # -- claims ------------------------------------------------------------
    def add_claim(self, claim_id: str, page: str, claim: str, evidence: str, work_id: str,
                  volatility: str, stale_after: str):
        self.db.execute(
            """INSERT INTO claims (claim_id, page, claim, evidence, work_id, volatility, stale_after, created)
               VALUES (?,?,?,?,?,?,?,?)""",
            (claim_id, page, claim, evidence, work_id, volatility, stale_after, now_iso()),
        )
        self.db.commit()

    def supersede(self, old_id: str, new_id: str):
        self.db.execute("UPDATE claims SET status='deprecated', superseded_by=? WHERE claim_id=?", (new_id, old_id))
        self.db.commit()

    def get_claim(self, claim_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM claims WHERE claim_id=?", (claim_id,)).fetchone()

    def export_claims_jsonl(self, path: Path):
        rows = self.db.execute("SELECT * FROM claims ORDER BY created, claim_id").fetchall()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(dict(r), sort_keys=True) + "\n" for r in rows))
