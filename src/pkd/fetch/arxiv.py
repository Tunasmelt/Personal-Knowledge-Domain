"""arXiv API fetcher (Atom feed). https://info.arxiv.org/help/api/user-manual.html"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import urlencode

from ..models import Item
from . import Getter, http_get

API = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_ID = re.compile(r"arxiv\.org/abs/(?P<id>[^v]+?)(?P<ver>v\d+)?$")


def build_query(query: str, categories: tuple[str, ...]) -> str:
    q = f"all:{query}" if not query.startswith(("all:", "ti:", "abs:")) else query
    if categories:
        q = f"({q}) AND ({' OR '.join(f'cat:{c}' for c in categories)})"
    return q


def parse_feed(xml: bytes, topic: str) -> list[Item]:
    root = ET.fromstring(xml)
    items = []
    for e in root.findall("a:entry", NS):
        raw_id = (e.findtext("a:id", default="", namespaces=NS) or "").strip()
        m = _ID.search(raw_id)
        if not m:
            continue
        title = " ".join((e.findtext("a:title", default="", namespaces=NS) or "").split())
        summary = " ".join((e.findtext("a:summary", default="", namespaces=NS) or "").split())
        lic = e.find("arxiv:license", NS)
        items.append(
            Item(
                source="arxiv",
                source_id=m.group("id"),
                version=m.group("ver") or "",
                url=f"https://arxiv.org/abs/{m.group('id')}",
                title=title,
                text=summary,
                topic=topic,
                published=(e.findtext("a:updated", default="", namespaces=NS) or "")[:10],
                licence=lic.text if lic is not None and lic.text else "",
            )
        )
    return items


def fetch(query: str, categories: tuple[str, ...], topic: str, since: datetime,
          max_results: int = 50, get: Getter = http_get) -> list[Item]:
    params = {
        "search_query": build_query(query, categories),
        "sortBy": "lastUpdatedDate",
        "sortOrder": "descending",
        "max_results": str(max_results),
    }
    items = parse_feed(get(f"{API}?{urlencode(params)}"), topic)
    cutoff = since.date().isoformat()
    return [i for i in items if not i.published or i.published >= cutoff]
