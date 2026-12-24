"""FETCH + STORE: run every configured query/feed/channel for every topic, dedup into SQLite,
advance per-source cursors only when every query for that source succeeded."""
from __future__ import annotations

from dataclasses import dataclass

from .config import Config, Topic
from .fetch import Getter, arxiv, hn, http_get, rss, window_start, youtube
from .store import Store, now_iso

ALL_SOURCES = ("arxiv", "hn", "rss", "youtube")


@dataclass
class IngestReport:
    fetched: int = 0
    inserted: int = 0
    failed_queries: int = 0


def _queries(topic: Topic, source: str) -> tuple[str, ...]:
    return {
        "arxiv": topic.arxiv_queries,
        "hn": topic.hn_queries,
        "rss": topic.rss_feeds,
        "youtube": topic.youtube_channels,
    }[source]


def _fetch_one(source: str, q: str, topic: Topic, since, cfg: Config, get: Getter, yt_fallback):
    if source == "arxiv":
        return arxiv.fetch(q, topic.arxiv_categories, topic.slug, since, get=get)
    if source == "hn":
        return hn.fetch(q, topic.slug, since, cfg.hn_min_points, get=get)
    if source == "rss":
        return rss.fetch(q, topic.slug, since, get=get)
    if source == "youtube":
        return youtube.fetch(q, topic.slug, since, get=get, fallback=yt_fallback)
    raise ValueError(f"unknown source {source}")


def ingest(cfg: Config, store: Store, get: Getter = http_get, sources: tuple[str, ...] | None = None,
           yt_fallback=None) -> IngestReport:
    sources = sources if sources is not None else ("arxiv", "hn")
    report = IngestReport()
    for topic in cfg.topics.values():
        for source in sources:
            queries = _queries(topic, source)
            if not queries:
                continue
            started = now_iso()
            since = window_start(store.get_cursor(source, topic.slug), cfg.overlap_days)
            all_ok = True
            for q in queries:
                try:
                    items = _fetch_one(source, q, topic, since, cfg, get, yt_fallback)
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
            if all_ok:
                store.set_cursor(source, topic.slug, started)
    return report
