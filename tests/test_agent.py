"""Agent mode: connector records in, deterministic checks, run branch out, state on a branch."""
import json
import shutil
import subprocess
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import ROOT

from pkd import agent
from pkd.config import load_config
from pkd.store import Store

ABSTRACT = ("We study prompt injection through tool descriptions in MCP servers. We find that 43 of 60 "
            "tested clients execute instructions embedded in tool metadata without confirmation.")
ARTICLE = " ".join(["Sandboxing MCP servers limits what a compromised tool can reach."] * 10)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def cfg():
    return load_config(ROOT / "config" / "topics.yaml")


@pytest.fixture
def repo(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    work = tmp_path / "work"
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
    return work


def task_for(tasks, source, topic):
    return next(t for t in tasks if t["source"] == source and t["topic"] == topic)


def test_plan_covers_every_source_and_shares_pages(cfg):
    tasks = agent.fetch_plan(cfg, Store(":memory:"), ("arxiv", "hn", "youtube", "rss"))
    expected = sum(2 + len(t.youtube_channels) + len(t.rss_feeds) for t in cfg.topics.values())
    assert len(tasks) == expected and len({t["task_id"] for t in tasks}) == expected
    query = parse_qs(urlsplit(task_for(tasks, "arxiv", "agent-security")["urls"][0]).query)["search_query"][0]
    assert 'all:"prompt injection"' in query and "submittedDate:[" in query and "cat:cs.CR" in query
    assert len({tuple(t["urls"]) for t in tasks if t["source"] == "hn"}) == 1   # one listing for all topics
    daily = agent.fetch_plan(cfg, Store(":memory:"), ("hn",), hn_hours=30)
    assert {t["source"] for t in daily} == {"hn"} and len(daily[0]["urls"]) == 1


def test_record_mappings():
    a = agent.record_to_item("arxiv_paper", {"arxiv_id": "2612.00001", "version": 2, "title": "T",
                                             "summary": ABSTRACT, "updated": "2026-12-20T00:00:00Z"}, "agent-security")
    assert a.source_id == "2612.00001" and a.version == "v2" and a.text == ABSTRACT
    hit = {"objectID": "42", "title": "Sandboxing MCP", "url": "https://x.example/s", "points": 120,
           "created_at": "2026-12-23T10:00:00Z"}
    h = agent.record_to_item("hn_story", {"hit": hit, "article": ARTICLE}, "mcp-servers", 50)
    assert h.points == 120 and h.text == ARTICLE
    assert agent.record_to_item("hn_story", {"hit": hit}, "mcp-servers", 50) is None          # headline only
    assert agent.record_to_item("hn_story", {"hit": {**hit, "points": 3}, "article": ARTICLE}, "mcp-servers", 50) is None
    assert agent.record_to_item("youtube_video", {"video_id": "abc", "full_text": "short"}, "voice-models") is None
    with pytest.raises(ValueError):
        agent.record_to_item("tweet", {}, "x")


def test_import_moves_cursor_only_when_every_task_succeeded(cfg):
    store = Store(":memory:")
    tasks = [t for t in agent.fetch_plan(cfg, store, ("rss",)) if t["topic"] == "agent-security"]
    assert len(tasks) >= 2
    rec = {"url": "https://x.example/post", "title": "T", "markdown": ARTICLE * 2}
    lines = [json.dumps({"task_id": tasks[0]["task_id"], "record": rec}),
             json.dumps({"task_id": tasks[0]["task_id"], "status": "ok"}),
             json.dumps({"task_id": tasks[1]["task_id"], "status": "failed", "error": "rate limited"}),
             "not json"]
    rep = agent.import_records(cfg, store, lines, tasks)
    assert rep["inserted"] == 1 and rep["tasks_failed"] == 1 and len(rep["bad_lines"]) == 1
    assert store.get_cursor("rss", "agent-security") is None
    ok = [json.dumps({"task_id": t["task_id"], "status": "ok"}) for t in tasks]
    rep = agent.import_records(cfg, store, [json.dumps({"task_id": tasks[0]["task_id"], "record": rec})] + ok, tasks)
    assert rep["duplicates"] == 1 and store.get_cursor("rss", "agent-security") is not None


def seed(cfg, store):
    tasks = agent.fetch_plan(cfg, store, ("arxiv",))
    t = task_for(tasks, "arxiv", "agent-security")
    agent.import_records(cfg, store, [json.dumps({"task_id": t["task_id"], "record": {
        "arxiv_id": "2612.00001", "title": "Prompt injection in MCP", "summary": ABSTRACT}})], tasks)
    return store.db.execute("SELECT work_id FROM items").fetchone()[0]


def proposal(wid, claim="Most tested MCP clients run instructions hidden in tool metadata."):
    return {"filter": [{"work_id": wid, "topic": "agent-security", "decision": "keep", "score": 0.9}],
            "patches": [{"page": "agent-security/prompt-injection.md", "section": "Findings", "claim": claim,
                         "evidence": "43 of 60 tested clients execute instructions embedded in tool metadata",
                         "work_id": wid, "volatility": "medium", "supersedes": None, "relations": []}]}


def test_checker_sees_only_claim_and_quote(cfg):
    todo = agent.check_todo(cfg, proposal("w_x"))
    assert set(todo[0]) == {"id", "claim", "quote"}
    fc = agent.FileChecker({todo[0]["id"]: "supported"})
    assert fc.check(todo[0]["claim"], todo[0]["quote"]) == "supported"
    assert fc.check("other claim", todo[0]["quote"]) == "unchecked"


def test_finish_commits_run_branch_and_needs_a_verdict(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    wid = seed(cfg, store)
    pk = agent.build_packet(cfg, store, repo, "2026-12-24-1800", "origin/main")
    assert pk["topics"][0]["items"][0]["work_id"] == wid
    prop = proposal(wid)
    # no verdict -> nothing accepted, no branch
    rep = agent.finish(cfg, store, repo, "2026-12-24-1800", prop, {}, "origin/main")
    assert rep["branch"] is None and rep["stats"]["accepted"] == 0
    assert "run/2026-12-24-1800" not in git(repo, "branch")
    verdicts = {p["id"]: "supported" for p in agent.check_todo(cfg, prop)}
    rep = agent.finish(cfg, store, repo, "2026-12-24-1801", prop, verdicts, "origin/main")
    assert rep["status"] == "ok" and rep["branch"] == "run/2026-12-24-1801"
    files = git(repo, "ls-tree", "-r", "--name-only", rep["branch"]).split()
    assert "wiki/pages/agent-security/prompt-injection.md" in files and "digests/2026-12-24-1801.md" in files
    assert not (repo / "wiki" / "pages" / "agent-security").exists()   # checkout untouched
    # the item was filtered, so it is not offered again
    assert agent.build_packet(cfg, store, repo, "x", "origin/main")["topics"] == []


def test_fabricated_quote_is_rejected_even_when_checker_agrees(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    wid = seed(cfg, store)
    prop = proposal(wid)
    prop["patches"][0]["evidence"] = "every client tested executed hidden instructions without exception"
    verdicts = {p["id"]: "supported" for p in agent.check_todo(cfg, prop)}
    rep = agent.finish(cfg, store, repo, "2026-12-24-1802", prop, verdicts, "origin/main")
    assert rep["stats"]["accepted"] == 0 and "evidence not found" in json.dumps(rep["stats"]["rejected_verify"])


def test_open_runs_counts_unmerged_remote_branches(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    wid = seed(cfg, store)
    prop = proposal(wid)
    verdicts = {p["id"]: "supported" for p in agent.check_todo(cfg, prop)}
    rep = agent.finish(cfg, store, repo, "2026-12-24-1803", prop, verdicts, "origin/main")
    git(repo, "push", "-q", "origin", rep["branch"])
    assert agent.open_runs_remote(repo) == ["run/2026-12-24-1803"]


def test_state_round_trip(cfg, repo, tmp_path):
    store = Store(repo / "data" / "pkd.sqlite")
    seed(cfg, store)
    (repo / "data" / "digests" / "daily").mkdir(parents=True)
    (repo / "data" / "digests" / "daily" / "2026-12-24.md").write_text("# digest\n")
    store.db.close()
    sha = agent.state_push(repo, "test state")
    assert sha and "main" in git(repo, "branch")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "remote.git"), str(clone)], check=True)
    assert agent.state_pull(clone)
    assert Store(clone / "data" / "pkd.sqlite").db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    assert (clone / "data" / "digests" / "daily" / "2026-12-24.md").exists()
    assert "pkd.sqlite" not in git(clone, "ls-tree", "-r", "--name-only", "origin/main")
    # second push appends to the same branch
    agent.state_push(repo, "again")
    assert int(git(repo, "rev-list", "--count", "origin/pkd-state").strip()) >= 1


def test_state_pull_on_first_run_is_false(repo):
    assert agent.state_pull(repo) is False


def test_daily_write_only_lists_stored_items(cfg, tmp_path):
    store = Store(":memory:")
    tasks = agent.fetch_plan(cfg, store, ("hn",), hn_hours=30)
    t = task_for(tasks, "hn", "mcp-servers")
    hit = {"objectID": "42", "title": "Sandboxing MCP", "url": "https://x.example/s", "points": 120}
    agent.import_records(cfg, store, [json.dumps({"task_id": t["task_id"], "record": {"hit": hit, "article": ARTICLE}})], tasks)
    wid = store.db.execute("SELECT work_id FROM items").fetchone()[0]
    pk = agent.daily_packet(cfg, store)
    assert pk["topics"][0]["items"][0]["work_id"] == wid
    path = agent.daily_write(cfg, store, tmp_path, [{"work_id": wid, "topic": "mcp-servers", "why": "sandboxing"},
                                                     {"work_id": "w_fake", "topic": "mcp-servers"},
                                                     {"work_id": wid, "topic": "voice-models"}])
    text = path.read_text()
    assert "[Sandboxing MCP](https://x.example/s)" in text and ": sandboxing" in text and text.count("- [") == 1


def _run_branch(repo, name, claims, edges, page):
    git(repo, "checkout", "-q", "-B", name, "origin/main")
    (repo / "wiki" / "claims.jsonl").write_text("".join(json.dumps(c, sort_keys=True) + "\n" for c in claims))
    (repo / "wiki" / "graph.jsonl").write_text("".join(json.dumps(e) + "\n" for e in edges))
    (repo / "wiki" / "pages" / page).write_text("page\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", name)
    git(repo, "push", "-q", "origin", name)
    git(repo, "checkout", "-q", "main")


def test_sync_runs_unions_claims_when_another_run_is_merged(repo):
    a = {"claim_id": "c_a", "created": "2026-12-24T18:30:00"}
    b = {"claim_id": "c_b", "created": "2026-12-24T18:45:00"}
    ea = {"src": "x", "type": "uses", "dst": "y", "claim_id": "c_a"}
    eb = {"src": "p", "type": "uses", "dst": "q", "claim_id": "c_b"}
    _run_branch(repo, "run/one", [a], [ea], "one.md")
    _run_branch(repo, "run/two", [b], [eb], "two.md")
    git(repo, "merge", "-q", "--no-edit", "origin/run/one")      # Harris merges the first run
    git(repo, "push", "-q", "origin", "main")
    rep = agent.sync_runs(repo)
    assert rep == [{"branch": "run/two", "status": "merged base (claims/graph unioned)"}]
    git(repo, "fetch", "-q", "origin")
    claims = [json.loads(x)["claim_id"] for x in git(repo, "show", "origin/run/two:wiki/claims.jsonl").splitlines()]
    edges = git(repo, "show", "origin/run/two:wiki/graph.jsonl").splitlines()
    assert claims == ["c_a", "c_b"] and len(edges) == 2
    git(repo, "merge", "-q", "--no-edit", "origin/run/two")      # now merges cleanly
    git(repo, "push", "-q", "origin", "main")
    assert agent.sync_runs(repo) == []


def test_sync_runs_leaves_other_conflicts_for_a_person(repo):
    _run_branch(repo, "run/one", [], [], "same.md")
    git(repo, "checkout", "-q", "-B", "run/two", "origin/main")
    (repo / "wiki" / "pages" / "same.md").write_text("different\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "two")
    git(repo, "push", "-q", "origin", "run/two")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-edit", "origin/run/one")
    git(repo, "push", "-q", "origin", "main")
    rep = agent.sync_runs(repo)
    assert rep == [{"branch": "run/two", "status": "needs a person", "conflicts": ["wiki/pages/same.md"]}]
