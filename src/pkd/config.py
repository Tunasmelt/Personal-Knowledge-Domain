"""Topic and fetch configuration (config/topics.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Topic:
    slug: str
    title: str
    description: str
    arxiv_categories: tuple[str, ...] = ()
    arxiv_queries: tuple[str, ...] = ()
    hn_queries: tuple[str, ...] = ()
    youtube_channels: tuple[str, ...] = ()
    rss_feeds: tuple[str, ...] = ()


@dataclass(frozen=True)
class Models:
    local_url: str = "http://localhost:11434"
    embed: str = "embeddinggemma"
    local_llm: str = "gemma4:e4b"
    propose: str = "claude-sonnet-5-5"
    check: str = "claude-haiku-5-5"


@dataclass(frozen=True)
class FilterCfg:
    prefilter_min: float = 0.30
    threshold: float = 0.60
    cap_per_topic: int = 8


@dataclass(frozen=True)
class RunCfg:
    max_budget_usd: float = 1.00
    time_limit_minutes: int = 120
    max_open_runs: int = 3
    sources: tuple[str, ...] = ("arxiv", "hn", "rss", "youtube")
    whisper_fallback: bool = False

    def __post_init__(self):
        object.__setattr__(self, "sources", tuple(self.sources))


@dataclass(frozen=True)
class DailyCfg:
    hn_lookback_hours: int = 30
    max_items: int = 15


@dataclass(frozen=True)
class Config:
    topics: dict[str, Topic]
    overlap_days: int = 12
    hn_min_points: int = 50
    arxiv_max: int = 20              # agent mode: most papers listed per topic per run
    youtube_max_transcripts: int = 8 # agent mode: transcripts per run (the one source that still costs credits)
    root: Path = field(default_factory=Path.cwd)
    models: Models = field(default_factory=Models)
    filter: FilterCfg = field(default_factory=FilterCfg)
    run: RunCfg = field(default_factory=RunCfg)
    daily: DailyCfg = field(default_factory=DailyCfg)


def load_config(path: Path) -> Config:
    data = yaml.safe_load(path.read_text())
    fetch = data.get("fetch", {})
    topics: dict[str, Topic] = {}
    for slug, t in data["topics"].items():
        arxiv = t.get("arxiv", {})
        hn = t.get("hn", {})
        topics[slug] = Topic(
            slug=slug,
            title=t["title"],
            description=t.get("description", ""),
            arxiv_categories=tuple(arxiv.get("categories", [])),
            arxiv_queries=tuple(arxiv.get("queries", [])),
            hn_queries=tuple(hn.get("queries", [])),
            youtube_channels=tuple(t.get("youtube", {}).get("channels", [])),
            rss_feeds=tuple(t.get("rss", {}).get("feeds", [])),
        )
    return Config(
        topics=topics,
        overlap_days=int(fetch.get("overlap_days", 12)),
        hn_min_points=int(fetch.get("hn_min_points", 50)),
        arxiv_max=int(fetch.get("arxiv_max", 20)),
        youtube_max_transcripts=int(fetch.get("youtube_max_transcripts", 8)),
        root=path.resolve().parent.parent,
        models=Models(**data.get("models", {})),
        filter=FilterCfg(**data.get("filter", {})),
        run=RunCfg(**data.get("run", {})),
        daily=DailyCfg(**data.get("daily", {})),
    )
