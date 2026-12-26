"""Gathering: which pages a run needs, saving connector results, and building records from them."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import ROOT

from pkd import agent, gather
from pkd.config import load_config
from pkd.store import Store

NOW = datetime.now(UTC)
DAY = NOW.date().isoformat()
LONG = " ".join(["Sandboxing MCP servers limits what a compromised tool can reach."] * 20)
# The shape TinyFish returns for a feed with include_selectors: lowercased tags, `<link/>` + bare address.
ARXIV = (f'<entry>\n<id>http://arxiv.org/abs/2612.00001v2</id>\n<title>Prompt &amp; injection</title>\n'
         f'<updated>{DAY}T00:00:00Z</updated>\n<link href="https://arxiv.org/abs/2612.00001v2" rel="alternate"/>\n'
         f'<summary>We test 60 clients.</summary>\n<published>{DAY}T00:00:00Z</published>\n</entry>')
RSS = (f'<item><title>Long post</title><link/>https://blog.example/long<guid ispermalink="false">urn:1</guid>'
       f'<pubdate>{NOW:%a, %d %b %Y} 08:00:00 GMT</pubdate><content:encoded><![CDATA[<p>{LONG} a &lt; b</p>]]></content:encoded></item>'
       f'<item><title>Teaser</title><link/>https://blog.example/teaser<pubdate>{NOW:%a, %d %b %Y} 07:00:00 GMT</pubdate>'
       f'<description>Short.</description></item>'
       f'<item><title>Cut off</title><link/>https://blog.example/cut<descr')
YT = (f'<entry><id>yt:video:vid1</id><yt:videoid>vid1</yt:videoid><title>A talk</title>'
      f'<link href="https://www.youtube.com/watch?v=vid1" rel="alternate"/><published>{DAY}T00:00:00+00:00</published></entry>')
HN = json.dumps({"nbHits": 2, "hits": [
    {"objectID": "1", "title": "MCP server security", "url": "https://site.example/a", "points": 90, "created_at": f"{DAY}T01:00:00Z"},
    {"objectID": "2", "title": "Ruby released", "url": "https://site.example/b", "points": 300, "created_at": f"{DAY}T01:00:00Z"}]})


@pytest.fixture
def cfg():
    return load_config(ROOT / "config" / "topics.yaml")


def page_for(url):
    if url.startswith(gather.ARXIV_API):
        return ARXIV
    if url.startswith(gather.HN_API):
        return HN
    return YT if "youtube.com" in url else RSS


def tool_result(urls, text=page_for, errors=()):
    """A saved tool result: the object as text inside a content block."""
    body = {"results": [{"url": u, "text": text(u)} for u in urls], "errors": list(errors)}
    return json.dumps([{"type": "text", "text": json.dumps(body)}])


def saved_todo(wd):
    return json.loads((wd / "todo.json").read_text())


def test_a_whole_run_from_plan_to_store(cfg, tmp_path):
    store = Store(":memory:")
    tasks = agent.fetch_plan(cfg, store, ("arxiv", "hn", "rss", "youtube"))
    state = gather.todo(cfg, store, tasks, tmp_path)
    todo = saved_todo(tmp_path)
    urls = [u for b in todo["batches"] for u in b["urls"]]
    assert len(urls) == len(set(urls)) == state["pages_missing"]
    assert all(len(b["urls"]) <= gather.BATCH for b in todo["batches"])
    assert all(sum(u.startswith(gather.ARXIV_API) for u in b["urls"]) <= gather.ARXIV_PER_BATCH for b in todo["batches"])
    for b in todo["batches"]:
        assert not gather.save_results(tasks, tmp_path, tool_result(b["urls"]))["failed"]

    # the feeds lead to an article whose feed entry is only a teaser; a full entry needs no page
    gather.todo(cfg, store, tasks, tmp_path)
    (batch,) = saved_todo(tmp_path)["batches"]
    assert batch["urls"][0] == "https://blog.example/teaser" and "https://blog.example/long" not in batch["urls"]
    assert batch["urls"][1].startswith(gather.HN_API)   # filler, so that the result is saved to a file
    rep = gather.save_results(tasks, tmp_path, tool_result(["https://blog.example/teaser"], lambda u: LONG + r" snake\_case"))
    assert rep["saved"] == 1

    state = gather.todo(cfg, store, tasks, tmp_path)
    assert state["candidates"] == {"stories": 2, "videos": 1}
    text = (tmp_path / "candidates.txt").read_text()
    assert "1 | 90 | MCP server security | site.example [mcp-servers]" in text and "vid1 |" in text
    (tmp_path / "picks.json").write_text(json.dumps({"hn": {"1": ["mcp-servers", "agent-security"]},
                                                     "youtube": {"vid1": ["mcp-servers"]}}))
    state = gather.todo(cfg, store, tasks, tmp_path)
    todo = saved_todo(tmp_path)
    assert todo["batches"][0]["urls"][0] == "https://site.example/a" and state["transcripts"] == ["vid1"]
    assert todo["transcripts"]["ops"][0]["args"]["video_id"] == "vid1"
    gather.save_results(tasks, tmp_path, tool_result(["https://site.example/a"], lambda u: LONG))
    gather.save_results(tasks, tmp_path, json.dumps({"success": True, "ops": [
        {"data": {"results": [{"data": {"video_id": "vid1", "full_text": "word " * 400, "has_transcript": True}}]}}]}))
    assert gather.todo(cfg, store, tasks, tmp_path)["next"] == "pkd agent collect"

    lines, rep = gather.collect(cfg, store, tasks, tmp_path)
    assert rep["tasks_failed"] == [] and rep["tasks_ok"] == len(tasks)
    imported = agent.import_records(cfg, store, lines, tasks)
    assert imported["bad_lines"] == [] and imported["tasks_failed"] == 0
    rows = {r["source"]: r for r in store.db.execute("SELECT * FROM items")}
    assert rows["arxiv"]["title"] == "Prompt & injection" and rows["arxiv"]["version"] == "v2"
    story = store.db.execute("SELECT work_id FROM items WHERE source='hn'").fetchone()[0]
    assert store.item_has_topic(story, "agent-security") and not store.item_has_topic(story, "voice-models")
    texts = [r["text"] for r in store.db.execute("SELECT text FROM items WHERE source='rss'")]
    assert any("a < b" in t for t in texts) and any("snake_case" in t for t in texts) and len(texts) == 2
    assert store.get_cursor("hn", "voice-models") and store.get_cursor("youtube", "mcp-servers")


def test_missing_transcript_holds_back_only_youtube(cfg, tmp_path):
    store = Store(":memory:")
    tasks = agent.fetch_plan(cfg, store, ("arxiv", "youtube"))
    urls = {u for t in tasks for u in t["urls"]}
    gather.save_results(tasks, tmp_path, tool_result(sorted(urls)))
    (tmp_path / "picks.json").write_text(json.dumps({"youtube": {"vid1": ["mcp-servers"]}}))
    lines, rep = gather.collect(cfg, store, tasks, tmp_path)
    assert rep["tasks_failed"] and all(f.startswith("youtube mcp-servers") for f in rep["tasks_failed"])
    agent.import_records(cfg, store, lines, tasks)
    assert store.get_cursor("arxiv", "mcp-servers") and store.get_cursor("youtube", "mcp-servers") is None
    # no captions is an answer, not a failure
    gather.save_results(tasks, tmp_path, json.dumps({"ops": [{"data": {"results": [
        {"data": {"video_id": "vid1", "full_text": None, "has_transcript": False}}]}}]}))
    assert gather.collect(cfg, store, tasks, tmp_path)[1]["tasks_failed"] == []


def test_bad_pages_are_retried_then_given_up_and_fail_their_task(cfg, tmp_path):
    store = Store(":memory:")
    tasks = [t for t in agent.fetch_plan(cfg, store, ("hn", "rss")) if t["topic"] == "agent-security"]
    hn = tasks[0]["urls"]
    cut = json.dumps({"nbHits": 5, "hits": []})
    for n in range(gather.MAX_TRIES):
        assert gather.todo(cfg, store, tasks, tmp_path)["pages_missing"] > 0
        rep = gather.save_results(tasks, tmp_path, tool_result(hn, lambda u: cut))
        assert "0 of 5 stories" in rep["failed"][0]
    feeds = [u for t in tasks[1:] for u in t["urls"]]
    rep = gather.save_results(tasks, tmp_path, tool_result([feeds[0]], lambda u: "Just a moment..."))
    assert rep["failed"] == [f"{feeds[0]}: not a feed"]
    gather.todo(cfg, store, tasks, tmp_path)
    left = [u for b in saved_todo(tmp_path)["batches"] for u in b["urls"]]
    assert feeds[0] in left and not set(hn) & set(left)   # the feed gets another try, the listing had three
    failed = gather.collect(cfg, store, tasks, tmp_path)[1]["tasks_failed"]
    assert any(f.startswith("hn agent-security") for f in failed)
    with pytest.raises(ValueError):
        gather.save_results(tasks, tmp_path, '{"error": "rate limited"}')


def test_empty_arxiv_search_is_confirmed_on_the_whole_page(cfg, tmp_path):
    store = Store(":memory:")
    tasks = agent.fetch_plan(cfg, store, ("arxiv",))[:1]
    url = tasks[0]["urls"][0]
    gather.save_results(tasks, tmp_path, tool_result([], errors=[{"url": url, "error": "selector_not_matched"}]))
    gather.todo(cfg, store, tasks, tmp_path)
    (batch,) = saved_todo(tmp_path)["batches"]
    assert batch["urls"] == [url] and "include_selectors" not in batch   # not taken as empty yet
    gather.save_results(tasks, tmp_path, tool_result([url], lambda u: 'arXiv Query: search_query=(all:"x") 0'))
    _, rep = gather.collect(cfg, store, tasks, tmp_path)
    assert rep["records"] == 0 and rep["tasks_ok"] == 1


def test_direct_fetch_when_the_network_is_open_and_when_it_is_closed(cfg, tmp_path):
    store = Store(":memory:")
    tasks = agent.fetch_plan(cfg, store, ("arxiv", "rss"))
    atom = (f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2612.00009v1</id>'
            f'<title>T</title><published>{DAY}</published><summary>{LONG}</summary>'
            f'<link rel="alternate" href="https://arxiv.org/abs/2612.00009v1"/></entry></feed>')
    rep = gather.fetch_direct(cfg, store, tasks, tmp_path / "open", get=lambda u: atom.encode(), pause=0)
    assert rep["refused_hosts"] == [] and gather.todo(cfg, store, tasks, tmp_path / "open")["pages_missing"] == 0
    assert gather.collect(cfg, store, tasks, tmp_path / "open")[1]["tasks_failed"] == []

    calls = []

    def refuse(url):
        calls.append(url)
        raise OSError("Tunnel connection failed: 403 Forbidden")
    assert gather.fetch_direct(cfg, store, tasks, tmp_path / "closed", get=refuse, pause=0)["direct"] == 0
    assert len(calls) == gather.GIVE_UP_AFTER
    assert gather.todo(cfg, store, tasks, tmp_path / "closed")["pages_missing"] > 0


def test_hn_listing_is_split_into_windows():
    urls = gather.hn_urls(NOW - timedelta(days=14), NOW, 50)
    assert len(urls) == 4 and "points%3E%3D50" in urls[0]
