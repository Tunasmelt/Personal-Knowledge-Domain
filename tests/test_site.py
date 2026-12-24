"""The wiki page's data file: built from pushed refs only, with unreviewed claims marked."""
import json
import shutil
import subprocess

import pytest
from conftest import ROOT

from pkd import agent
from pkd.config import load_config
from pkd.daily import DailyReport, render
from pkd.models import Item
from pkd.site import display_title, parse_digest, site_data, write_site
from pkd.store import Store

QUOTE = "43 of 60 tested clients execute instructions embedded in tool metadata without confirmation"

QUOTE2 = "A confirmation prompt before each tool call stopped every one of these attacks"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def cfg():
    return load_config(ROOT / "config" / "topics.yaml")


@pytest.fixture
def repo(tmp_path, cfg):
    """A repo with one pushed, unmerged run (two linked pages), pushed state and a daily digest."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    work.mkdir()
    shutil.copytree(ROOT / "config", work / "config")
    (work / ".gitignore").write_text("data/\n")
    (work / "wiki" / "pages").mkdir(parents=True)
    (work / "wiki" / "pages" / ".gitkeep").write_text("")
    git(work, "init", "-q", "-b", "main")
    git(work, "config", "user.email", "t@t")
    git(work, "config", "user.name", "t")
    git(work, "add", ".")
    git(work, "commit", "-qm", "init")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "-q", "-u", "origin", "main")
    store = Store(work / "data" / "pkd.sqlite")
    wid, _ = store.add_item(Item(source="arxiv", source_id="1", url="https://arxiv.org/abs/1", title="Tool metadata",
                                 text=f"We find that {QUOTE}. {QUOTE2}.", topic="mcp-servers", published="2026-12-01"))
    store.db.execute("INSERT INTO item_topics (work_id, topic) VALUES (?, 'agent-security')", (wid,))
    store.db.commit()
    claim = "43 of 60 tested clients execute instructions embedded in tool metadata"
    patch = {"section": "Findings", "claim": claim, "evidence": QUOTE, "work_id": wid, "volatility": "low",
             "supersedes": None, "relations": []}
    proposal = {"filter": [], "patches": [
        {**patch, "page": "agent-security/tool-metadata.md"},
        {**patch, "page": "mcp-servers/mcp-clients.md", "claim": QUOTE2, "evidence": QUOTE2,
         "relations": [{"type": "uses", "target": "agent-security/tool-metadata.md"}]}]}
    verdicts = {c["id"]: "supported" for c in agent.check_todo(cfg, proposal)}
    rep = agent.finish(cfg, store, work, "2026-12-24-0900", proposal, verdicts)
    assert rep["stats"]["accepted"] == 2, rep["stats"]["rejected_verify"]
    git(work, "push", "-q", "origin", "run/2026-12-24-0900")
    daily = work / "data" / "digests" / "daily"
    daily.mkdir(parents=True)
    (daily / "2026-12-24.md").write_text("## MCP servers\n\n- [A [new] server](https://e.com/a) (90 points): useful\n")
    agent.state_push(work, "t")
    return work


def test_unmerged_run_is_pending_then_accepted_after_merge(repo, cfg):
    d = site_data(cfg, repo)
    assert {c["review"] for c in d["claims"]} == {"pending"} and len(d["pages"]) == 2
    assert d["runs"][0]["pending"] == 2
    git(repo, "merge", "-q", "--no-ff", "-m", "m", "run/2026-12-24-0900")
    git(repo, "push", "-q", "origin", "main")
    d = site_data(cfg, repo)
    assert {c["review"] for c in d["claims"]} == {"accepted"} and d["runs"][0]["pending"] == 0
    assert all(len(s["claims"]) == 1 for p in d["pages"] for s in p["sections"])   # not listed twice


def test_links_sources_and_digest_are_published_without_source_text(repo, cfg):
    d = site_data(cfg, repo)
    assert [(e["src"], e["type"], e["dst"]) for e in d["links"]] == [
        ("mcp-servers/mcp-clients.md", "uses", "agent-security/tool-metadata.md")]
    assert d["sources"][0]["title"] == "Tool metadata" and "text" not in d["sources"][0]
    assert d["digests"] == [{"date": "2026-12-24", "items": [
        {"topic": "MCP servers", "title": "A [new] server", "url": "https://e.com/a", "points": 90, "why": "useful"}]}]


def test_write_site_emits_page_and_valid_json(repo, cfg, tmp_path):
    rep = write_site(cfg, repo, tmp_path / "out")
    assert rep["claims"] == 2 and rep["pending"] == 2
    assert json.loads((tmp_path / "out" / "wiki.json").read_text())["pages"]
    assert "wiki.json" in (tmp_path / "out" / "index.html").read_text()


def test_empty_repo_still_builds(repo, cfg):
    git(repo, "push", "-q", "origin", "--delete", "pkd-state", "run/2026-12-24-0900")
    git(repo, "fetch", "-q", "--prune", "origin")
    d = site_data(cfg, repo)
    assert d["claims"] == [] and d["pages"] == [] and d["runs"] == []


def test_digest_format_round_trips():
    from datetime import UTC, datetime
    rep = DailyReport(picked=[{"topic": "t", "topic_title": "T", "title": "X", "url": "https://e.com", "points": 5,
                               "score": 0.9, "why": "because"}])
    assert parse_digest(render(rep, datetime(2026, 12, 24, tzinfo=UTC)))[0]["why"] == "because"


def test_display_title_fixes_acronyms():
    assert display_title("Mcp tool design") == "MCP tool design"
