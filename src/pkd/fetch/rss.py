"""RSS / Atom feeds for blogs and articles. Uses the feed's full content when it has it; otherwise
fetches the article page and extracts its text (trafilatura if installed, else a plain HTML strip)."""
from __future__ import annotations

import hashlib
from datetime import datetime

from ..models import Item
from . import Getter, http_get
from .feeds import html_to_text, parse_feed

MIN_WORDS = 120


def extract_article(page: bytes) -> str:
    try:
        import trafilatura  # optional

        text = trafilatura.extract(page.decode("utf-8", "replace"))
        if text:
            return text
    except ImportError:
        pass
    return html_to_text(page.decode("utf-8", "replace"))


def fetch(feed_url: str, topic: str, since: datetime, get: Getter = http_get, fetch_pages: bool = True) -> list[Item]:
    cutoff = since.date().isoformat()
    items = []
    for e in parse_feed(get(feed_url)):
        if e["published"] and e["published"] < cutoff:
            continue
        text = html_to_text(e["html"])
        if len(text.split()) < MIN_WORDS and fetch_pages and e["url"]:
            try:
                text = extract_article(get(e["url"]))
            except Exception:
                pass
        if len(text.split()) < MIN_WORDS:
            continue   # too thin to carry claims
        sid = hashlib.sha1((e["id"] or e["url"]).encode()).hexdigest()[:16]
        items.append(Item(source="rss", source_id=sid, url=e["url"], title=e["title"], text=text,
                          topic=topic, published=e["published"]))
    return items
