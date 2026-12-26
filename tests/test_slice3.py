"""Slice 3: RSS + YouTube sources, multi-topic items, the page graph, daily digest, scheduler files."""
import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from conftest import ROOT
from pkd.apply import apply_results
from pkd.config import load_config
from pkd.daily import run_daily
from pkd.fetch import rss, youtube
from pkd.fetch.feeds import html_to_text, parse_feed
from pkd.ingest import ingest
from pkd.library import Library
from pkd.lint import lint_all
from pkd.mcp_server import build_server
from pkd.models import Item
from pkd.patch import parse_patch
from pkd.schedule import write_schedule
from pkd.store import Store
from pkd.verify import verify_claims

WORDS = " ".join(f"word{i}" for i in range(400))
SINCE = datetime(2026, 12, 1, tzinfo=timezone.utc)

RSS = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title>
<item><title>Full post</title><link>https://blog.example/full</link><guid>g1</guid>
<pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;{WORDS}&lt;/p&gt;</description></item>
<item><title>Teaser</title><link>https://blog.example/teaser</link><guid>g2</guid>
<pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate><description>short teaser</description></item>
<item><title>Old</title><link>https://blog.example/old</link><guid>g3</guid>
<pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate><description>{WORDS}</description></item>
</channel></rss>""".encode()

ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Atom post</title><link rel="alternate" href="https://atom.example/a"/><id>tag:a</id>
<updated>2026-12-10T08:00:00Z</updated><content type="html">&lt;p&gt;Hello &lt;b&gt;there&lt;/b&gt;&lt;/p&gt;</content></entry>
</feed>""".encode()

YT = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
<entry><id>yt:video:abc123</id><yt:videoId>abc123</yt:videoId><title>Agent evals talk</title>
<link rel="alternate" href="https://www.youtube.com/watch?v=abc123"/><published>2026-12-12T00:00:00+00:00</published>
<media:group><media:description>desc</media:description></media:group></entry>
<entry><id>yt:video:nocap</id><yt:videoId>nocap</yt:videoId><title>No captions</title>
<link rel="alternate" href="https://www.youtube.com/watch?v=nocap"/><published>2026-12-13T00:00:00+00:00</published></entry>
</feed>""".encode()


# -- sources --------------------------------------------------------------

def test_parse_feed_rss_atom_youtube():
    rss_entries = parse_feed(RSS)
    assert [e["url"] for e in rss_entries][:2] == ["https://blog.example/full", "https://blog.example/teaser"]
    assert rss_entries[0]["published"].startswith("2026-12-14")
    atom = parse_feed(ATOM)[0]
    assert atom["url"] == "https://atom.example/a" and html_to_text(atom["html"]) == "Hello there"
    yt = parse_feed(YT)
    assert [e["video_id"] for e in yt] == ["abc123", "nocap"]


def test_html_to_text_skips_scripts():
    assert html_to_text("<p>keep</p><script>alert(1)</script><nav>menu</nav>") == "keep"


def test_rss_uses_feed_text_then_page_and_skips_old():
    pages = {"https://feed": RSS, "https://blog.example/teaser": f"<html><p>{WORDS}</p></html>".encode()}
    items = rss.fetch("https://feed", "agent-harnesses", SINCE, get=pages.__getitem__)
    assert [i.url for i in items] == ["https://blog.example/full", "https://blog.example/teaser"]
    assert all(i.source == "rss" and len(i.text.split()) >= rss.MIN_WORDS for i in items)


def test_youtube_transcript_and_fallback():
    get = {youtube.FEED.format("UC1"): YT}.__getitem__
    items = youtube.fetch("UC1", "agent-evals-inference", SINCE, get=get,
                          transcribe=lambda v: WORDS if v == "abc123" else None)
    assert [i.source_id for i in items] == ["abc123"]
    items = youtube.fetch("UC1", "agent-evals-inference", SINCE, get=get,
                          transcribe=lambda v: WORDS if v == "abc123" else None, fallback=lambda v: WORDS)
    assert [i.source_id for i in items] == ["abc123", "nocap"]
    assert items[0].url == "https://www.youtube.com/watch?v=abc123"


def test_config_topics_all_have_sources_and_scope():
    cfg = load_config(ROOT / "config" / "topics.yaml")
    assert set(cfg.topics) == {
        "agent-orchestration", "llm-judge-distillation", "voice-models", "agent-evals-inference",
        "agent-security", "mcp-servers", "agent-harnesses", "agent-memory", "retrieval-knowledge-graphs",
        "small-local-models", "coding-agents", "post-training-rl", "browser-computer-use", "human-oversight-ux"}
    for t in cfg.topics.values():
        assert t.title and t.description and t.arxiv_categories, t.slug
        assert t.arxiv_queries and t.hn_queries, t.slug
    assert sum(len(t.youtube_channels) for t in cfg.topics.values()) > 0
    assert sum(len(t.rss_feeds) for t in cfg.topics.values()) > 0
    assert cfg.run.sources == ("arxiv", "hn", "rss", "youtube")
    assert cfg.daily.max_items > 0


def test_ingest_only_requested_sources_and_logs_failures(cfg):
    store = Store(":memory:")
    asked = []

    def get(url):
        asked.append(url)
        raise OSError("offline")
    r = ingest(cfg, store, get=get, sources=("rss",))
    assert asked and all("hn.algolia" not in u and "arxiv" not in u for u in asked)
    assert r.failed_queries == sum(len(t.rss_feeds) for t in cfg.topics.values())
    assert store.get_cursor("rss", next(iter(cfg.topics))) is None


def test_one_item_can_serve_two_topics(store):
    a = Item(source="hn", source_id="1", url="https://x.example/post", title="T", text="same text " * 50,
             topic="mcp-servers")
    b = Item(source="hn", source_id="1", url="https://x.example/post", title="T", text="same text " * 50,
             topic="agent-security")
    wid, new = store.add_item(a)
    wid2, new2 = store.add_item(b)
    assert new and not new2 and wid == wid2
    assert store.item_has_topic(wid, "mcp-servers") and store.item_has_topic(wid, "agent-security")
    assert {r["work_id"] for r in store.unfiltered_items("agent-security")} == {wid}


# -- graph ----------------------------------------------------------------

TOPICS = {"mcp-servers", "agent-security"}


def patch(**kw):
    p = {"page": "agent-security/prompt-injection.md", "section": "Findings",
         "claim": "Most tested MCP clients run instructions hidden in tool metadata.",
         "evidence": "43 of 60 tested clients execute instructions embedded in tool metadata",
         "work_id": "W"}
    p.update(kw)
    return p


class Yes:
    def check(self, claim, evidence):
        return "supported"


@pytest.mark.parametrize("rels", [
    [{"type": "owns", "target": "mcp-servers/tools.md"}],
    [{"type": "uses", "target": "../etc/passwd"}],
    [{"type": "uses", "target": "unknown/x.md"}],
    [{"type": "uses", "target": "agent-security/prompt-injection.md"}],
    [{"type": "uses", "target": "mcp-servers/a.md", "extra": 1}],
    "not a list",
])
def test_bad_relations_are_rejected(rels):
    parsed = parse_patch(json.dumps({"patches": [patch(relations=rels)]}), TOPICS)
    assert not parsed.claims and parsed.rejected


def test_relations_written_only_with_accepted_claims_to_existing_pages(store, paper, tmp_path):
    pages = tmp_path / "pages"
    rel = [{"type": "part_of", "target": "mcp-servers/tool-metadata.md"},
           {"type": "related_to", "target": "mcp-servers/never-created.md"}]
    parsed = parse_patch(json.dumps({"patches": [
        patch(work_id=paper.work_id, relations=rel),
        patch(work_id=paper.work_id, page="mcp-servers/tool-metadata.md", section="Notes",
              claim="Clients read tool descriptions as instructions."),
    ]}), TOPICS)
    assert len(parsed.claims) == 2
    store.db.execute("INSERT OR IGNORE INTO item_topics VALUES (?, 'mcp-servers')", (paper.work_id,))
    store.db.commit()
    apply_results(verify_claims(parsed.claims, store, Yes()), store, pages)
    text = (pages / "agent-security/prompt-injection.md").read_text()
    assert "x-relations:" in text and "target: mcp-servers/tool-metadata.md" in text
    assert "## Related" in text and "[[mcp-servers/tool-metadata]]" in text
    assert "never-created" not in text            # target page does not exist, so no link
    assert lint_all(pages) == []
    out = tmp_path / "graph.jsonl"
    store.export_graph_jsonl(out)
    assert [json.loads(l)["dst"] for l in out.read_text().splitlines()] == ["mcp-servers/tool-metadata.md"]


def test_lint_flags_dangling_relation(tmp_path):
    page = tmp_path / "mcp-servers" / "a.md"
    page.parent.mkdir()
    page.write_text("---\nokf_version: \"0.1\"\ntitle: A\ntopic: mcp-servers\nupdated: 2026-12-20\n"
                    "x-relations:\n  - {type: uses, target: mcp-servers/gone.md}\n---\n# A\n")
    assert any("does not exist" in p for p in lint_all(tmp_path))


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def page(title, topic, claims, rels=()):
    rel = "".join(f"  - {{type: {t}, target: {d}}}\n" for t, d in rels)
    body = "".join(f"- {c} ([source](https://s)) ^c_{i:012x}\n" for i, c in enumerate(claims))
    return (f"---\nokf_version: \"0.1\"\ntitle: \"{title}\"\ntopic: {topic}\nupdated: 2026-12-20\n"
            + (f"x-relations:\n{rel}" if rels else "") + f"---\n# {title}\n## Notes\n{body}")


@pytest.fixture
def graph_repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "t@t")
    git(tmp_path, "config", "user.name", "t")
    files = {
        "agent-security/prompt-injection.md": page("Prompt injection", "agent-security",
            ["Tool descriptions can carry hidden instructions."], [("part_of", "mcp-servers/tool-metadata.md")]),
        "mcp-servers/tool-metadata.md": page("Tool metadata", "mcp-servers",
            ["Servers describe each tool with a name and JSON schema."], [("uses", "mcp-servers/json-schema.md")]),
        "mcp-servers/json-schema.md": page("JSON schema", "mcp-servers", ["Input schemas follow draft 2020-12."]),
        "voice-models/asr.md": page("ASR", "voice-models", ["Streaming ASR emits partial transcripts."]),
    }
    for name, text in files.items():
        p = tmp_path / "wiki" / "pages" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "reviewed")
    return tmp_path


def test_related_walks_links_both_ways(graph_repo):
    lib = Library(graph_repo)
    one = lib.related("mcp-servers/tool-metadata.md", hops=1)
    assert {r["page"] for r in one} == {"agent-security/prompt-injection.md", "mcp-servers/json-schema.md"}
    two = lib.related("agent-security/prompt-injection.md", hops=2)
    assert [(r["page"], r["hops"]) for r in two] == [("mcp-servers/tool-metadata.md", 1),
                                                      ("mcp-servers/json-schema.md", 2)]
    assert lib.related("voice-models/asr.md") == []


def test_search_expands_along_graph(graph_repo):
    lib = Library(graph_repo)
    plain = lib.search("hidden instructions", hops=0)
    assert {h["page"] for h in plain} == {"agent-security/prompt-injection.md"}
    hybrid = lib.search("hidden instructions", hops=2)
    pages = [h["page"] for h in hybrid]
    assert pages[0] == "agent-security/prompt-injection.md"
    assert "mcp-servers/tool-metadata.md" in pages and "voice-models/asr.md" not in pages
    via = next(h for h in hybrid if h["page"] == "mcp-servers/tool-metadata.md")["via"]
    assert "part_of" in via


def test_mcp_related_tool(graph_repo):
    import asyncio
    server = build_server(graph_repo)
    out = str(asyncio.run(server.call_tool("related", {"page": "mcp-servers/json-schema.md"})))
    assert "untrusted-excerpt" in out and "tool-metadata" in out


# -- daily ----------------------------------------------------------------

class KeywordLLM:
    def embed(self, texts):
        return [[1.0, 0.0] if "mcp" in t.lower() or "server" in t.lower() else [0.0, 1.0] for t in texts]

    def generate_json(self, prompt, schema):
        return {"relevant": "yes" if "mcp" in prompt.lower().split("source title:")[-1] else "no", "confidence": 90}


def test_daily_digest_ranks_recent_hn_without_touching_filter(cfg, tmp_path):
    store = Store(":memory:")
    now = datetime(2026, 12, 23, 7, 30, tzinfo=timezone.utc)
    store.add_item(Item(source="hn", source_id="1", url="https://a", title="MCP server sandboxing",
                        text="mcp server text " * 20, topic="mcp-servers", points=200))
    store.add_item(Item(source="hn", source_id="2", url="https://b", title="Unrelated gadget",
                        text="gadget " * 20, topic="mcp-servers", points=900))
    rep = run_daily(cfg, store, tmp_path, llm=KeywordLLM(), fetch=False, now=now)
    assert [p["url"] for p in rep.picked] == ["https://a"]
    text = rep.path.read_text()
    assert rep.path.name == "2026-12-23.md" and "[MCP server sandboxing](https://a)" in text
    assert store.db.execute("SELECT COUNT(*) FROM filter_decisions").fetchone()[0] == 0


def test_daily_falls_back_to_points_when_model_is_down(cfg, tmp_path):
    class Down:
        def embed(self, texts):
            raise ConnectionRefusedError("ollama not running")
    store = Store(":memory:")
    store.add_item(Item(source="hn", source_id="1", url="https://a", title="A", text="x " * 50,
                        topic="mcp-servers", points=10))
    rep = run_daily(cfg, store, tmp_path, llm=Down(), fetch=False)
    assert rep.picked and "points" in rep.ranked_by


def test_daily_ignores_old_items(cfg, tmp_path):
    store = Store(":memory:")
    store.add_item(Item(source="hn", source_id="1", url="https://a", title="MCP", text="mcp " * 50,
                        topic="mcp-servers", points=10))
    rep = run_daily(cfg, store, tmp_path, llm=KeywordLLM(), fetch=False,
                    now=datetime.now(timezone.utc) + timedelta(days=3))
    assert rep.picked == [] and "Nothing relevant" in rep.path.read_text()


# -- schedule -------------------------------------------------------------

@pytest.mark.parametrize("os_name,names", [
    ("windows", ["pkd-daily.xml", "pkd-weekly.xml"]),
    ("macos", ["com.pkd.daily.plist", "com.pkd.weekly.plist"]),
    ("linux", ["pkd-daily.service", "pkd-daily.timer", "pkd-weekly.service", "pkd-weekly.timer"]),
])
def test_schedule_files(tmp_path, os_name, names):
    root = tmp_path / "my repo"
    root.mkdir()
    written = write_schedule(root, os_name, tmp_path / "out", "06:15", "sat", "10:00", python="/usr/bin/python3")
    assert sorted(p.name for p in written) == sorted(names)
    texts = {p.name: p.read_text(encoding="utf-16" if os_name == "windows" else "utf-8") for p in written}
    joined = "\n".join(texts.values())
    assert "-m pkd" in joined or "<string>pkd</string>" in joined
    assert "Install:" in joined
    if os_name == "windows":
        assert "<Saturday />" in texts["pkd-weekly.xml"] and "T06:15:00" in texts["pkd-daily.xml"]
        assert "StartWhenAvailable>true" in joined
    if os_name == "macos":
        assert "<key>Weekday</key><integer>6</integer>" in texts["com.pkd.weekly.plist"]
        import plistlib
        for t in texts.values():
            plistlib.loads(t.encode())
    if os_name == "linux":
        assert "OnCalendar=Sat *-*-* 10:00:00" in texts["pkd-weekly.timer"]
        assert "Persistent=true" in texts["pkd-daily.timer"]
        assert '"' + str(root) + '"' in texts["pkd-daily.service"]


def test_schedule_rejects_bad_times(tmp_path):
    with pytest.raises(ValueError):
        write_schedule(tmp_path, "linux", tmp_path, "25:00")
    with pytest.raises(ValueError):
        write_schedule(tmp_path, "linux", tmp_path, weekly_on="funday")
