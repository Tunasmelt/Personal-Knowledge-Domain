"""FETCH + STORE: run every configured query for every topic, dedup into SQLite, advance cursors."""
from __future__ import annotations

from dataclasses import dataclass

from .config import Config
from .fetch import Getter, arxiv, hn, http_get, window_start
from .store import Store, now_iso


@dataclass
class IngestReport:
    fetched: int = 0
    inserted: int = 0
    failed_queries: int = 0


def ingest(cfg: Config, store: Store, get: Getter = http_get, sources: tuple[str, ...] = ("arxiv", "hn")) -> IngestReport:
    report = IngestReport()
    for topic in cfg.topics.values():
        for source in sources:
            started = now_iso()
            since = window_start(store.get_cursor(source, topic.slug), cfg.overlap_days)
            queries = topic.arxiv_queries if source == "arxiv" else topic.hn_queries
            all_ok = True
            for q in queries:
                try:
                    if source == "arxiv":
                        items = arxiv.fetch(q, topic.arxiv_categories, topic.slug, since, get=get)
                    else:
                        items = hn.fetch(q, topic.slug, since, cfg.hn_min_points, get=get)
                except Exception as exc:  # each failed query is logged on its own, never merged
                    store.log_attempt(source, q, topic.slug, started, False, 0, repr(exc))
                    report.failed_queries += 1
                    all_ok = False
                    continue
                store.log_attempt(source, q, topic.slug, started, True, len(items))
                report.fetched += len(items)
                for item in items:
                    _, inserted = store.add_item(item)
                    report.inserted += int(inserted)
            # Only advance the cursor when every query for this source/topic succeeded.
            if all_ok and queries:
                store.set_cursor(source, topic.slug, started)
    return report
