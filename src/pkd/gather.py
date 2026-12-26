"""Agent mode, gathering: which pages a run needs, who fetches them, and turning them into records.

Every source except video transcripts is a plain page at its official address (the arXiv API, the
Hacker News search API, blog and YouTube channel feeds, articles), so there are two interchangeable
ways to get one:

  direct    pkd fetches it itself, when the environment's network allows the host. No quota.
  connector the session passes ready-made batches to a page-fetch connector (TinyFish fetch_content)
            and hands the saved tool result to `pkd agent save`. The session never retypes a page.

Pages are kept in data/agent/<run>/pages/. `todo` says what is still missing, so a run can stop and
continue at any point. Hacker News stories and videos are chosen by the session from candidates.txt."""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote_plus, urlencode, urlsplit

from .config import Config, Topic
from .dedup import canonical_url
from .fetch import Getter, http_get
from .fetch.feeds import _date, html_to_text, parse_feed
from .fetch.rss import MIN_WORDS, extract_article
from .store import Store

ARXIV_API = "https://export.arxiv.org/api/query"
HN_API = "https://hn.algolia.com/api/v1/search_by_date"
YOUTUBE_FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
BATCH = 10               # URLs per connector call
ARXIV_PER_BATCH = 3      # arXiv asks for gentle use; don't send it ten queries at once
HN_WINDOW_DAYS = 4       # one listing page per window keeps each well under 1000 stories and 1 MB
FEED_ENTRIES = 5         # newest entries taken per feed per run
MAX_TRIES = 3
GIVE_UP_AFTER = 2        # hosts refused before pkd stops trying the network itself
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


# -- addresses ----------------------------------------------------------------

def arxiv_url(topic: Topic, since: datetime, now: datetime, max_results: int) -> str:
    """One query per topic: any of its searches, in its categories, submitted since the last run."""
    def fielded(q: str) -> str:
        return re.sub(r'"[^"]+"|[\w-]+', lambda m: m[0] if m[0] in ("AND", "OR", "ANDNOT") else f"all:{m[0]}", q)

    query = "(" + " OR ".join(f"({fielded(q)})" for q in topic.arxiv_queries) + ")"
    if topic.arxiv_categories:
        query += f" AND ({' OR '.join(f'cat:{c}' for c in topic.arxiv_categories)})"
    query += f" AND submittedDate:[{since:%Y%m%d%H%M} TO {now:%Y%m%d%H%M}]"
    return f"{ARXIV_API}?" + urlencode({"search_query": query, "sortBy": "relevance", "sortOrder": "descending",
                                        "max_results": max_results})


def hn_urls(since: datetime, now: datetime, min_points: int) -> list[str]:
    """Every story over the points floor, in windows. Filtering happens here, not by search phrase:
    the search is typo-tolerant and would need one call per phrase."""
    urls, start = [], since
    while start < now:
        end = min(start + timedelta(days=HN_WINDOW_DAYS), now)
        urls.append(f"{HN_API}?" + urlencode({
            "tags": "story", "hitsPerPage": 1000,
            "numericFilters": f"created_at_i>{int(start.timestamp())},created_at_i<={int(end.timestamp())},"
                              f"points>={min_points}"}))
        start = end
    return urls


# -- page cache ---------------------------------------------------------------

def _key(url: str) -> str:
    return hashlib.sha1(unquote_plus(url).encode()).hexdigest()[:16]


class Pages:
    def __init__(self, wd: Path):
        self.dir = wd / "pages"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, url: str) -> Path:
        return self.dir / f"{_key(url)}.json"

    def entry(self, url: str) -> dict | None:
        p = self._path(url)
        return json.loads(p.read_text()) if p.exists() else None

    def text(self, url: str) -> str | None:
        return (self.entry(url) or {}).get("text")

    def put(self, url: str, text: str, via: str) -> None:
        self._path(url).write_text(json.dumps({"url": url, "text": text, "via": via}))

    def fail(self, url: str, error: str, plain: bool = False) -> None:
        """plain: ask for the whole page next time, not just its entries."""
        old = self.entry(url) or {}
        if "text" not in old:
            self._path(url).write_text(json.dumps({"url": url, "error": error[:300], "plain": plain,
                                                   "tries": old.get("tries", 0) + 1}))

    def open(self, url: str) -> bool:
        """Still worth asking for: neither fetched nor given up on."""
        e = self.entry(url)
        return e is None or ("text" not in e and e["tries"] < MAX_TRIES)


# -- parsing --------------------------------------------------------------------

def _tag(block: str, name: str) -> str:
    m = re.search(rf"<{name}(?:\s[^>]*)?>(.*?)</{name}>", block, re.S | re.I)
    if not m:
        return ""
    body = m[1].strip()
    if not body.startswith("<![CDATA["):
        body = html.unescape(body)
    return re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", body, flags=re.S).strip()


def feed_entries(text: str) -> list[dict]:
    """Entries of an RSS or Atom feed. Takes the real XML, and also the HTML-ised form a page-fetch
    connector returns: lowercased tags, `<link/>` followed by the bare address, no root element,
    possibly cut off in the middle of the last entry (which is then dropped)."""
    try:
        if strict := parse_feed(text.encode()):
            return strict
    except ET.ParseError:
        pass
    out = []
    for m in re.finditer(r"<(entry|item)(?:\s[^>]*)?>(.*?)</\1>", text, re.S | re.I):
        b = m[2]
        link = (re.search(r'<link[^>]*href="([^"]+)"[^>]*rel="alternate"', b, re.I)
                or re.search(r'<link[^>]*rel="alternate"[^>]*href="([^"]+)"', b, re.I)
                or re.search(r'<link[^>]*href="([^"]+)"', b, re.I)
                or re.search(r"<link\s*/?>\s*(https?://[^\s<]+)", b, re.I))
        guid = _tag(b, "guid") or _tag(b, "id")
        url = html.unescape(link[1]) if link else (guid if guid.startswith("http") else "")
        out.append({
            "id": guid or url, "url": url, "title": " ".join(_tag(b, "title").split()),
            "html": _tag(b, "content:encoded") or _tag(b, "content") or _tag(b, "summary")
                    or _tag(b, "description") or _tag(b, "media:description"),
            "published": _date(_tag(b, "published") or _tag(b, "pubdate") or _tag(b, "updated")),
            "video_id": _tag(b, "yt:videoid"), "description": _tag(b, "media:description"),
        })
    return out


def is_feed(text: str) -> bool:
    return re.search(r"<(feed|rss|rdf|entry|item)[\s>:]", text[:3000], re.I) is not None


def hn_hits(text: str) -> list[dict]:
    data = json.loads(text)
    hits = data["hits"]
    if data.get("nbHits", len(hits)) > len(hits):
        raise ValueError(f"listing holds {len(hits)} of {data['nbHits']} stories")
    return hits


def _unescape_md(text: str) -> str:
    return re.sub(r"\\([_*\[\]#~|>`-])", r"\1", text)


# -- what the run needs -------------------------------------------------------------

def load_picks(wd: Path) -> dict | None:
    p = wd / "picks.json"
    return json.loads(p.read_text()) if p.exists() else None


def _stored(store: Store, url: str, topic: str) -> bool:
    row = store.db.execute("SELECT work_id FROM items WHERE canon_url=?", (canonical_url(url),)).fetchone()
    return bool(row and store.item_has_topic(row["work_id"], topic))


def _feed_items(task: dict, text: str) -> list[dict]:
    since = task["since"][:10]
    fresh = [e for e in feed_entries(text) if e["url"] and (not e["published"] or e["published"] >= since)]
    return sorted(fresh, key=lambda e: e["published"], reverse=True)[:FEED_ENTRIES]


def _needs_page(e: dict) -> bool:
    return len(html_to_text(e["html"]).split()) < MIN_WORDS


def _stories(tasks: list[dict], pages: Pages) -> dict[str, dict]:
    out = {}
    for u in {u for t in tasks if t["source"] == "hn" for u in t["urls"]}:
        text = pages.text(u)
        if text:
            out.update({str(h["objectID"]): h for h in hn_hits(text)})
    return out


def _videos(tasks: list[dict], pages: Pages) -> dict[str, dict]:
    out = {}
    for t in tasks:
        if t["source"] == "youtube" and pages.text(t["urls"][0]):
            for e in feed_entries(pages.text(t["urls"][0])):
                if e["video_id"] and e["published"] >= t["since"][:10]:
                    v = out.setdefault(e["video_id"], {**e, "topics": []})
                    v["topics"].append(t["topic"])
    return out


def picked_videos(cfg: Config, picks: dict | None) -> list[str]:
    return list((picks or {}).get("youtube", {}))[: cfg.youtube_max_transcripts]


def wanted(cfg: Config, store: Store, tasks: list[dict], pages: Pages, picks: dict | None) -> list[dict]:
    """Every page the run needs so far: listings first, then what the listings and picks lead to."""
    want: dict[str, str] = {}
    for t in tasks:
        for u in t["urls"]:
            want.setdefault(u, "json" if t["source"] == "hn" else "feed")
        if t["source"] == "rss" and pages.text(t["urls"][0]):
            for e in _feed_items(t, pages.text(t["urls"][0])):
                if _needs_page(e) and not _stored(store, e["url"], t["topic"]):
                    want.setdefault(e["url"], "article")
    stories = _stories(tasks, pages)
    for sid in (picks or {}).get("hn", {}):
        if stories.get(sid, {}).get("url"):
            want.setdefault(stories[sid]["url"], "article")
    return [{"url": u, "kind": "plain" if (pages.entry(u) or {}).get("plain") else k} for u, k in want.items()]


def batches(reqs: list[dict], filler: str | None = None) -> list[dict]:
    """Ready-made arguments for the page-fetch connector. A short batch of articles gets an
    already-fetched listing added: only a large tool result is saved to a file, and a file is what
    `pkd agent save` reads."""
    out = []
    listings = [r for r in reqs if r["kind"] == "feed"]
    arxiv = [r["url"] for r in listings if r["url"].startswith(ARXIV_API)]
    feeds = [r["url"] for r in listings if not r["url"].startswith(ARXIV_API)]
    while arxiv or feeds:
        urls, arxiv = arxiv[:ARXIV_PER_BATCH], arxiv[ARXIV_PER_BATCH:]
        room = BATCH - len(urls)
        urls, feeds = urls + feeds[:room], feeds[room:]
        out.append({"urls": urls, "format": "html", "include_selectors": ["entry", "item"], "ttl": 0})
    for kind, extra in (("json", {"ttl": 0}), ("plain", {"ttl": 0}), ("article", {})):
        urls = [r["url"] for r in reqs if r["kind"] == kind]
        for i in range(0, len(urls), BATCH):
            chunk = urls[i:i + BATCH]
            if kind != "json" and len(chunk) < BATCH and filler:
                chunk = chunk + [filler]
            out.append({"urls": chunk, "format": "markdown", **extra})
    return out


def transcript_call(video_ids: list[str]) -> dict:
    """Arguments for firecrawl_batch_create. The batch form, because its result is always a file."""
    return {"ops": [{"op": "alexandria", "provider": "youtube-com", "tool": "videos/video_transcript",
                     "args": {"video_id": v, "text_only": True}} for v in video_ids],
            "export": {"format": "jsonl", "inline": False}}


def write_candidates(cfg: Config, store: Store, tasks: list[dict], pages: Pages, wd: Path) -> dict:
    """candidates.txt: every new story and video, one line each, for the session to pick from."""
    known = {r["source_id"] for r in store.db.execute("SELECT source_id FROM items WHERE source IN ('hn','youtube')")}
    topics = {t["topic"] for t in tasks if t["source"] == "hn"}

    def hints(title: str) -> str:
        hit = [s for s in cfg.topics if s in topics and
               any(re.search(rf"\b{re.escape(q)}s?\b", title, re.I) for q in cfg.topics[s].hn_queries)]
        return f" [{', '.join(hit)}]" if hit else ""

    stories = sorted((h for i, h in _stories(tasks, pages).items() if i not in known),
                     key=lambda h: -(h.get("points") or 0))
    videos = [(i, v) for i, v in _videos(tasks, pages).items() if i not in known]
    lines = ["# Hacker News: id | points | title | site"]
    lines += [f"{h['objectID']} | {h.get('points')} | {h.get('title')} | "
              f"{urlsplit(h.get('url') or '').hostname or 'text post'}{hints(h.get('title') or '')}" for h in stories]
    lines += ["", "# Videos: id | published | title | topics that follow the channel"]
    lines += [f"{i} | {v['published']} | {v['title']} | {', '.join(v['topics'])}" for i, v in videos]
    (wd / "candidates.txt").write_text("\n".join(lines) + "\n")
    return {"stories": len(stories), "videos": len(videos)}


def todo(cfg: Config, store: Store, tasks: list[dict], wd: Path) -> dict:
    """What is still missing. Writes todo.json, and candidates.txt while nothing has been picked."""
    pages, picks = Pages(wd), load_picks(wd)
    need = [r for r in wanted(cfg, store, tasks, pages, picks) if pages.open(r["url"])]
    listing_open = any(r["kind"] != "article" for r in need)
    choosable = any(t["source"] in ("hn", "youtube") for t in tasks)
    out: dict = {"pages_missing": len(need), "candidates": None, "transcripts": []}
    if picks is None and choosable and not listing_open:
        out["candidates"] = write_candidates(cfg, store, tasks, pages, wd)
    tr = _transcripts(wd)
    out["transcripts"] = [v for v in picked_videos(cfg, picks) if v not in tr]
    filler = next((u for t in tasks if t["source"] == "hn" for u in t["urls"] if pages.text(u)), None)
    todo_batches = batches(need, filler)
    (wd / "todo.json").write_text(json.dumps({"batches": todo_batches,
                                             "transcripts": transcript_call(out["transcripts"]) if out["transcripts"] else None},
                                             indent=2))
    out["batches"] = len(todo_batches)
    if need:
        out["next"] = "fetch every batch in todo.json, then `pkd agent save`"
    elif out["candidates"]:
        out["next"] = "read candidates.txt, write picks.json, then `pkd agent fetch`"
    elif out["transcripts"]:
        out["next"] = "fetch the transcripts in todo.json in one call, `pkd agent save` the result, then `pkd agent collect`"
    else:
        out["next"] = "pkd agent collect"
    return out


# -- getting pages -------------------------------------------------------------------

def fetch_direct(cfg: Config, store: Store, tasks: list[dict], wd: Path, get: Getter = http_get,
                 pause: float = 3.0) -> dict:
    """Fetch what the network lets pkd reach itself. A host whose first request fails is left to the
    connector for this call, and articles are only tried once some listing has come in directly."""
    pages, picks = Pages(wd), load_picks(wd)
    refused: set[str] = set()
    got = 0
    open_net = any(json.loads(p.read_text()).get("via") == "direct" for p in pages.dir.glob("*.json"))
    for _ in range(2):   # the second pass reaches articles that the first pass's feeds lead to
        for r in wanted(cfg, store, tasks, pages, picks):
            host = urlsplit(r["url"]).hostname or ""
            if not pages.open(r["url"]) or host in refused or (r["kind"] == "article" and not open_net):
                continue
            try:
                raw = get(r["url"])
                text = extract_article(raw) if r["kind"] == "article" else raw.decode("utf-8", "replace")
                pages.put(r["url"], text, "direct")
                got, open_net = got + 1, True
            except Exception:
                refused.add(host)
                if not got and len(refused) >= GIVE_UP_AFTER:
                    return {"direct": 0}   # a closed network: leave everything to the connector
                continue
            if r["url"].startswith(ARXIV_API):
                time.sleep(pause)   # the arXiv API asks for one request every three seconds
    return {"direct": got, "refused_hosts": sorted(refused)}


def _payload(raw: str) -> dict:
    """The object inside a saved tool result: bare, or wrapped in text content blocks."""
    obj = json.loads(raw)
    if isinstance(obj, list):
        obj = json.loads("".join(b.get("text", "") for b in obj))
    if not isinstance(obj, dict) or not ("results" in obj or "ops" in obj):
        raise ValueError("neither a page-fetch result nor a transcript result")
    return obj


def _save_transcripts(wd: Path, ops: list[dict]) -> dict:
    """transcripts.json: video id -> text, or null when the video has no captions. A call that failed
    leaves its video out, so it is asked for again."""
    tr = _transcripts(wd)
    rep: dict = {"saved": 0, "already_had": 0, "failed": []}
    for op in ops:
        got = [r.get("data") or {} for r in (op.get("data") or {}).get("results") or []]
        d = next((d for d in got if d.get("video_id") and
                  (d.get("full_text") or d.get("has_transcript") is False)), None)
        if d:
            tr[d["video_id"]] = d.get("full_text") or None
            rep["saved"] += 1
        else:
            rep["failed"].append(str(op.get("error") or "no transcript in the answer")[:200])
    (wd / "transcripts.json").write_text(json.dumps(tr))
    return rep


def save_results(tasks: list[dict], wd: Path, raw: str) -> dict:
    """Store one saved connector result: pages (TinyFish fetch_content, Parallel web_fetch) or video
    transcripts (Firecrawl firecrawl_batch_create)."""
    pages = Pages(wd)
    listings = {_key(u): t["source"] for t in tasks for u in t["urls"]}
    rep: dict = {"saved": 0, "already_had": 0, "failed": []}
    obj = _payload(raw)
    if "results" not in obj:
        return _save_transcripts(wd, obj["ops"])
    for r in obj["results"]:
        url, text = r["url"], r.get("text") or r.get("full_content") or ""
        if pages.text(url) is not None:
            rep["already_had"] += 1
            continue
        kind = listings.get(_key(url))
        problem = None
        if kind == "hn":
            try:
                hn_hits(text)
            except (ValueError, KeyError) as exc:
                problem = f"not a complete story listing: {exc}"
        elif kind == "arxiv" and "arXiv Query" in text and "arxiv.org/abs/" not in text:
            text = ""   # the whole answer, and it lists no papers
        elif kind and not is_feed(text):
            problem = "not a feed"
        elif not kind:
            text = _unescape_md(text)
            problem = None if text.strip() else "empty page"
        if problem:
            pages.fail(url, problem)
            rep["failed"].append(f"{url}: {problem}")
        else:
            pages.put(url, text, "connector")
            rep["saved"] += 1
    for e in obj.get("errors") or []:
        url, why = e.get("url", ""), str(e.get("error") or e.get("code") or e.get("error_type") or e)
        # An arXiv search without results has no entries to select, but a feed that does have entries
        # sometimes gets this error too, so an empty search must be seen in the whole page.
        plain = "selector_not_matched" in json.dumps(e) and url.startswith(ARXIV_API)
        if pages.text(url) is None:
            pages.fail(url, why, plain)
            rep["failed"].append(f"{url}: {why}")
    return rep


# -- records ------------------------------------------------------------------------

def _transcripts(wd: Path) -> dict:
    p = wd / "transcripts.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _arxiv_records(text: str) -> list[dict]:
    out = []
    for e in feed_entries(text):
        m = re.search(r"arxiv\.org/abs/(.+?)(?:v(\d+))?$", e["id"])
        if m:
            out.append({"arxiv_id": m[1], "version": m[2], "title": e["title"], "summary": e["html"],
                        "published": e["published"]})
    return out


def collect(cfg: Config, store: Store, tasks: list[dict], wd: Path) -> tuple[list[str], dict]:
    """records.jsonl lines for `pkd agent import`, built only from fetched pages and transcripts."""
    pages, picks, tr = Pages(wd), load_picks(wd), _transcripts(wd)
    stories, videos = _stories(tasks, pages), _videos(tasks, pages)
    lines: list[str] = []
    rep: dict = {"records": 0, "tasks_ok": 0, "tasks_failed": [], "articles_missing": []}

    def add(task: dict, record: dict) -> None:
        lines.append(json.dumps({"task_id": task["task_id"], "record": record}))
        rep["records"] += 1

    def article(url: str) -> str:
        text = pages.text(url) or ""
        if not text and url not in rep["articles_missing"]:
            rep["articles_missing"].append(url)
        return text

    for t in tasks:
        error = next((f"{u}: {(pages.entry(u) or {}).get('error', 'not fetched')}"
                      for u in t["urls"] if pages.text(u) is None), None)
        if error is None and t["source"] in ("hn", "youtube") and picks is None:
            error = "candidates were not judged (no picks.json)"
        if error is None and t["source"] == "arxiv":
            for rec in _arxiv_records(pages.text(t["urls"][0]) or ""):
                add(t, rec)
        elif error is None and t["source"] == "hn":
            for sid, topics in picks.get("hn", {}).items():
                h = stories.get(sid)
                if h and t["topic"] in topics:
                    rec = {"hit": {**h, "story_text": html_to_text(h.get("story_text") or "")}}
                    add(t, {**rec, "article": article(h["url"])} if h.get("url") else rec)
        elif error is None and t["source"] == "rss":
            for e in _feed_items(t, pages.text(t["urls"][0]) or ""):
                if _stored(store, e["url"], t["topic"]):
                    continue
                body = article(e["url"]) if _needs_page(e) else html_to_text(e["html"])
                add(t, {"url": e["url"], "title": e["title"], "published": e["published"], "markdown": body})
        elif error is None and t["source"] == "youtube":
            here = {e["video_id"] for e in feed_entries(pages.text(t["urls"][0]) or "")}
            for vid in picked_videos(cfg, picks):
                if vid not in here or vid not in videos or t["topic"] not in picks["youtube"][vid]:
                    continue
                if vid not in tr:
                    error = f"transcript of {vid} not fetched"
                elif tr[vid]:   # null: the video has no captions, nothing to come back for
                    add(t, {"video_id": vid, "title": videos[vid]["title"],
                            "published_at": videos[vid]["published"], "full_text": tr[vid]})
        if error:
            lines.append(json.dumps({"task_id": t["task_id"], "status": "failed", "error": error}))
            rep["tasks_failed"].append(f"{t['source']} {t['topic']}: {error}")
        else:
            lines.append(json.dumps({"task_id": t["task_id"], "status": "ok"}))
            rep["tasks_ok"] += 1
    return lines, rep
