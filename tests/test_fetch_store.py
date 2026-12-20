from datetime import datetime, timezone

from conftest import FIX
from pkd.dedup import canonical_url, is_near_duplicate
from pkd.fetch import arxiv, hn
from pkd.ingest import ingest
from pkd.models import Item


def test_canonical_url_strips_tracking_and_arxiv_versions():
    assert canonical_url("http://www.Example.com/a/?utm_source=x&b=1#frag") == "https://example.com/a?b=1"
    assert canonical_url("https://arxiv.org/pdf/2601.01234v3.pdf") == "https://arxiv.org/abs/2601.01234"


def test_arxiv_parse_and_window():
    since = datetime(2099, 1, 1, tzinfo=timezone.utc)
    items = arxiv.fetch("x", ("cs.CR",), "agent-security", since, get=lambda url: (FIX / "arxiv.xml").read_bytes())
    assert [(i.source_id, i.version) for i in items] == [("2601.01234", "v2")]
    assert items[0].title == "Securing Tool Calls in Model Context Protocol Servers"
    assert "creativecommons" in items[0].licence


def test_arxiv_query_includes_categories():
    assert arxiv.build_query('"prompt injection"', ("cs.CR", "cs.AI")) == '(all:"prompt injection") AND (cat:cs.CR OR cat:cs.AI)'


def test_hn_min_points_filter():
    items = hn.parse_hits((FIX / "hn.json").read_bytes(), "mcp-servers", 50)
    assert [i.source_id for i in items] == ["111"]


def test_store_dedup_layers(store):
    a = Item(source="hn", source_id="1", url="https://x.com/post?utm_source=a", title="t", text="alpha beta gamma delta epsilon zeta", topic="mcp-servers")
    assert store.add_item(a)[1]
    same_url = Item(source="hn", source_id="2", url="https://www.x.com/post/", title="t", text="different", topic="mcp-servers")
    assert store.add_item(same_url) == (a.work_id, False)
    same_text = Item(source="arxiv", source_id="9", url="https://y.com", title="t", text="Alpha, beta gamma delta epsilon zeta!", topic="mcp-servers")
    assert store.add_item(same_text) == (a.work_id, False)
    new_version = Item(source="hn", source_id="1", version="v2", url="https://z.com", title="t", text="totally new words here now", topic="mcp-servers")
    assert store.add_item(new_version)[1]


def test_near_duplicate():
    base = " ".join(f"word{i}" for i in range(100))
    assert is_near_duplicate(base, base + " extra")
    assert not is_near_duplicate(base, " ".join(f"other{i}" for i in range(100)))


def test_ingest_advances_cursor_only_on_success(cfg, store):
    def get(url):
        if "arxiv" in url:
            return (FIX / "arxiv.xml").read_bytes()
        raise OSError("network down")
    r = ingest(cfg, store, get=get)
    assert r.failed_queries > 0 and r.inserted >= 1
    assert store.get_cursor("arxiv", "agent-security") is not None
    assert store.get_cursor("hn", "agent-security") is None
    failed = store.db.execute("SELECT COUNT(*) FROM fetch_attempts WHERE ok=0").fetchone()[0]
    assert failed == r.failed_queries
