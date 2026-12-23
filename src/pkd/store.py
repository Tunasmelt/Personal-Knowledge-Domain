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
    run_id        TEXT,
    created       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS item_topics (     -- one stored item can matter to several topics
    work_id  TEXT NOT NULL REFERENCES items(work_id),
    topic    TEXT NOT NULL,
    PRIMARY KEY (work_id, topic)
);

CREATE TABLE IF NOT EXISTS filter_decisions (
    work_id   TEXT NOT NULL REFERENCES items(work_id),
    topic     TEXT NOT NULL,
    decision  TEXT NOT NULL,          -- keep | drop | overflow
    prescore  REAL,
    score     REAL,
    run_id    TEXT NOT NULL,
    PRIMARY KEY (work_id, topic)
);

CREATE TABLE IF NOT EXISTS summaries (
    work_id       TEXT PRIMARY KEY REFERENCES items(work_id),
    summary       TEXT NOT NULL,
    key_passages  TEXT NOT NULL,      -- JSON list, each verified verbatim against the item text
    run_id        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relations (       -- typed links between pages (the graph layer)
    src_page  TEXT NOT NULL,
    type      TEXT NOT NULL,
    dst_page  TEXT NOT NULL,
    claim_id  TEXT NOT NULL REFERENCES claims(claim_id),   -- the accepted claim that justifies the link
    PRIMARY KEY (src_page, type, dst_page)
);

CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    started     TEXT NOT NULL,
    finished    TEXT,
    status      TEXT NOT NULL,        -- running | ok | skipped | failed
    branch      TEXT,
    cost_usd    REAL NOT NULL DEFAULT 0,
    stats       TEXT                  -- JSON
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
            self.db.execute("INSERT OR IGNORE INTO item_topics (work_id, topic) VALUES (?,?)", (dup, item.topic))
            self.db.commit()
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
        self.db.execute("INSERT OR IGNORE INTO item_topics (work_id, topic) VALUES (?,?)", (item.work_id, item.topic))
        self.db.commit()
        return item.work_id, True

    def item_has_topic(self, work_id: str, topic: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM item_topics WHERE work_id=? AND topic=?", (work_id, topic)
        ).fetchone() is not None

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
                  volatility: str, stale_after: str, run_id: str | None = None):
        self.db.execute(
            """INSERT INTO claims (claim_id, page, claim, evidence, work_id, volatility, stale_after, run_id, created)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (claim_id, page, claim, evidence, work_id, volatility, stale_after, run_id, now_iso()),
        )
        self.db.commit()

    def supersede(self, old_id: str, new_id: str):
        self.db.execute("UPDATE claims SET status='deprecated', superseded_by=? WHERE claim_id=?", (new_id, old_id))
        self.db.commit()

    def get_claim(self, claim_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM claims WHERE claim_id=?", (claim_id,)).fetchone()

    def active_claims(self, page_prefix: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT claim_id, page, claim FROM claims WHERE status='active' AND page LIKE ? ORDER BY page, created",
            (f"{page_prefix}%",),
        ).fetchall()

    # -- pipeline state ----------------------------------------------------
    def unfiltered_items(self, topic: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT i.* FROM items i JOIN item_topics t ON t.work_id=i.work_id AND t.topic=? "
            "LEFT JOIN filter_decisions f ON f.work_id=i.work_id AND f.topic=t.topic "
            "WHERE f.work_id IS NULL ORDER BY i.first_seen",
            (topic,),
        ).fetchall()

    def record_filter(self, work_id: str, decision: str, prescore: float | None, score: float | None,
                      run_id: str, topic: str):
        self.db.execute(
            "INSERT OR REPLACE INTO filter_decisions (work_id, topic, decision, prescore, score, run_id) "
            "VALUES (?,?,?,?,?,?)",
            (work_id, topic, decision, prescore, score, run_id),
        )
        self.db.commit()

    def has_summary(self, work_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM summaries WHERE work_id=?", (work_id,)).fetchone() is not None

    def save_summary(self, work_id: str, summary: str, passages: list[str], run_id: str):
        self.db.execute(
            "INSERT OR REPLACE INTO summaries (work_id, summary, key_passages, run_id) VALUES (?,?,?,?)",
            (work_id, summary, json.dumps(passages), run_id),
        )
        self.db.commit()

    def summaries_for_run(self, run_id: str, topic: str) -> list[sqlite3.Row]:
        """Summaries of items this run kept for this topic (a summary is shared across topics)."""
        return self.db.execute(
            "SELECT s.*, i.title, i.url, i.source FROM summaries s JOIN items i ON i.work_id=s.work_id "
            "JOIN filter_decisions f ON f.work_id=s.work_id AND f.topic=? AND f.decision='keep' AND f.run_id=? "
            "ORDER BY i.first_seen",
            (topic, run_id),
        ).fetchall()

    def start_run(self, run_id: str):
        self.db.execute("INSERT INTO runs (run_id, started, status) VALUES (?,?,'running')", (run_id, now_iso()))
        self.db.commit()

    def finish_run(self, run_id: str, status: str, branch: str | None, cost: float, stats: dict):
        self.db.execute(
            "UPDATE runs SET finished=?, status=?, branch=?, cost_usd=?, stats=? WHERE run_id=?",
            (now_iso(), status, branch, cost, json.dumps(stats, sort_keys=True), run_id),
        )
        self.db.commit()

    def reconcile(self, merged_ids: set[str], open_run_ids: set[str]):
        """Claims from a run branch that was deleted without merging are marked rejected, and a claim
        they superseded becomes active again, so the store matches what Harris actually accepted."""
        rows = self.db.execute(
            "SELECT claim_id, run_id FROM claims WHERE status IN ('active','deprecated') AND run_id IS NOT NULL"
        ).fetchall()
        for r in rows:
            if r["claim_id"] not in merged_ids and r["run_id"] not in open_run_ids:
                self.db.execute("UPDATE claims SET status='rejected' WHERE claim_id=?", (r["claim_id"],))
                self.db.execute(
                    "UPDATE claims SET status='active', superseded_by=NULL WHERE superseded_by=?", (r["claim_id"],)
                )
        self.db.commit()

    def add_relation(self, src: str, rtype: str, dst: str, claim_id: str):
        self.db.execute(
            "INSERT OR IGNORE INTO relations (src_page, type, dst_page, claim_id) VALUES (?,?,?,?)",
            (src, rtype, dst, claim_id),
        )
        self.db.commit()

    def page_relations(self, page: str) -> list[sqlite3.Row]:
        """Outgoing links of a page whose justifying claim was not rejected."""
        return self.db.execute(
            "SELECT r.type, r.dst_page FROM relations r JOIN claims c ON c.claim_id=r.claim_id "
            "WHERE r.src_page=? AND c.status != 'rejected' ORDER BY r.type, r.dst_page",
            (page,),
        ).fetchall()

    def export_graph_jsonl(self, path: Path, only: set[str] | None = None):
        """One edge per line: {src, type, dst, claim_id}. Only edges whose claim is still live."""
        rows = self.db.execute(
            "SELECT r.* FROM relations r JOIN claims c ON c.claim_id=r.claim_id WHERE c.status != 'rejected' "
            "ORDER BY r.src_page, r.type, r.dst_page"
        ).fetchall()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w") as f:
            for r in rows:
                if only is None or r["claim_id"] in only:
                    f.write(json.dumps({"src": r["src_page"], "type": r["type"], "dst": r["dst_page"],
                                        "claim_id": r["claim_id"]}) + "\n")

    def export_claims_jsonl(self, path: Path, only: set[str] | None = None):
        rows = self.db.execute("SELECT * FROM claims WHERE status != 'rejected' ORDER BY created, claim_id").fetchall()
        if only is not None:
            rows = [r for r in rows if r["claim_id"] in only]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(dict(r), sort_keys=True) + "\n" for r in rows))
