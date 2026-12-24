"""Hacker News fetcher via the Algolia search API. https://hn.algolia.com/api"""
from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import urlencode

from ..models import Item
from . import Getter, http_get

API = "https://hn.algolia.com/api/v1/search_by_date"


def parse_hits(payload: bytes, topic: str, min_points: int) -> list[Item]:
    data = json.loads(payload)
    items = []
    for h in data.get("hits", []):
        points = h.get("points") or 0
        if points < min_points:
            continue
        oid = str(h["objectID"])
        hn_url = f"https://news.ycombinator.com/item?id={oid}"
        title = h.get("title") or h.get("story_title") or ""
        text = h.get("story_text") or title
        items.append(
            Item(
                source="hn",
                source_id=oid,
                url=h.get("url") or hn_url,
                title=title,
                text=text,
                topic=topic,
                published=(h.get("created_at") or "")[:10],
                points=points,
            )
        )
    return items


def fetch(query: str, topic: str, since: datetime, min_points: int,
          get: Getter = http_get, hits_per_page: int = 50) -> list[Item]:
    params = {
        "query": query,
        "tags": "story",
        "numericFilters": f"created_at_i>{int(since.timestamp())},points>={min_points}",
        "hitsPerPage": str(hits_per_page),
    }
    return parse_hits(get(f"{API}?{urlencode(params)}"), topic, min_points)
