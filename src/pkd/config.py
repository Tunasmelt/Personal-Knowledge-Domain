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


@dataclass(frozen=True)
class Config:
    topics: dict[str, Topic]
    overlap_days: int = 12
    hn_min_points: int = 50
    root: Path = field(default_factory=Path.cwd)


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
        )
    return Config(
        topics=topics,
        overlap_days=int(fetch.get("overlap_days", 12)),
        hn_min_points=int(fetch.get("hn_min_points", 50)),
        root=path.resolve().parent.parent,
    )
