"""Shared RSS 2.0 / Atom parsing (stdlib only) and HTML-to-text."""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
MEDIA = "{http://search.yahoo.com/mrss/}"
YT = "{http://www.youtube.com/xml/schemas/2015}"


class _Text(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "aside", "form"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "pre", "blockquote", "section", "article"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    p = _Text()
    p.feed(markup or "")
    text = "".join(p.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", html.unescape(text))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _date(s: str | None) -> str:
    if not s:
        return ""
    s = s.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError):
        return ""


def parse_feed(xml: bytes) -> list[dict]:
    """Return entries as dicts: id, url, title, html, published, (video_id, description for YouTube)."""
    root = ET.fromstring(xml)
    out = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link = e.find(f"{ATOM}link[@rel='alternate']")
            if link is None:   # note: Elements without children are falsy, so no `or` here
                link = e.find(f"{ATOM}link")
            group = e.find(f"{MEDIA}group")
            desc = group.findtext(f"{MEDIA}description", default="") if group is not None else ""
            body = e.findtext(f"{ATOM}content") or e.findtext(f"{ATOM}summary") or desc
            out.append({
                "id": (e.findtext(f"{ATOM}id") or "").strip(),
                "url": link.get("href", "") if link is not None else "",
                "title": " ".join((e.findtext(f"{ATOM}title") or "").split()),
                "html": body or "",
                "published": _date(e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")),
                "video_id": (e.findtext(f"{YT}videoId") or "").strip(),
                "description": desc,
            })
        return out
    for it in root.iter("item"):
        out.append({
            "id": (it.findtext("guid") or it.findtext("link") or "").strip(),
            "url": (it.findtext("link") or "").strip(),
            "title": " ".join((it.findtext("title") or "").split()),
            "html": it.findtext(CONTENT) or it.findtext("description") or "",
            "published": _date(it.findtext("pubDate")),
            "video_id": "",
            "description": "",
        })
    return out
