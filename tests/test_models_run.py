import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import ROOT
from pkd.config import FilterCfg, load_config
from pkd.costs import Budget, BudgetExceeded, call_cost
from pkd.filter import calibrate, filter_items, judge_score
from pkd.models import Item
from pkd.propose import PATCH_SCHEMA, propose
from pkd.run import Lock, RunLocked, open_run_branches, run_cycle
from pkd.store import Store
from pkd.summarise import summarise

PAPER = ("We study prompt injection through tool descriptions in MCP servers. We find that 43 of 60 "
         "tested clients execute instructions embedded in tool metadata without confirmation.")


class FakeLLM:
    """Embeds by keyword overlap; judges 'yes' when the text mentions injection."""

    def __init__(self, passages=None):
        self.passages = passages
        self.calls = 0

    def embed(self, texts):
        keys = ["prompt", "injection", "mcp", "tool", "agent", "security"]
        return [[1.0 + t.lower().count(k) for k in keys] + [0.0] if any(k in t.lower() for k in keys) else [0.0] * 6 + [1.0] for t in texts]

    def generate_json(self, prompt, schema):
        self.calls += 1
        if "relevant" in schema["properties"]:
            yes = "injection" in prompt.lower().split("source text:")[-1]
            return {"relevant": "yes" if yes else "no", "confidence": 90}
        return {"summary": "Most MCP clients obey tool metadata.",
                "key_passages": self.passages or ["43 of 60 tested clients execute instructions embedded in tool metadata",
                                                  "a sentence the model invented"]}


class Usage:
    input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 2000, 500, 0, 0


def make_sender(patches_fn, stop="end_turn"):
    sent = []

    def send(params):
        sent.append(params)
        return json.dumps({"patches": patches_fn(params)}), params["model"], Usage(), stop
    send.sent = sent
    return send


class Yes:
    def check(self, claim, evidence):
        return "supported"


def topic(cfg, slug="agent-security"):
    return cfg.topics[slug]


@pytest.fixture
def cfg():
    return load_config(ROOT / "config" / "topics.yaml")


# -- filter / summarise -----------------------------------------------------

def test_filter_prefilter_judge_cap_overflow(cfg):
    items = [{"work_id": f"w{i}", "title": f"Prompt injection study {i}", "text": PAPER} for i in range(3)]
    items.append({"work_id": "off", "title": "Gardening tips", "text": "Tomatoes like sun."})
    items.append({"work_id": "meh", "title": "MCP tool registry launch", "text": "A new MCP tool registry is live."})
    res = filter_items(items, topic(cfg), FilterCfg(prefilter_min=0.3, threshold=0.6, cap_per_topic=2), FakeLLM())
    assert len(res.keep) == 2 and len(res.overflow) == 1
    assert {s.work_id for s in res.drop} == {"off", "meh"}
    off = next(s for s in res.drop if s.work_id == "off")
    assert off.score is None   # dropped by the embedding pre-filter, never sent to the judge


def test_empty_week_is_allowed(cfg):
    res = filter_items([], topic(cfg), cfg.filter, FakeLLM())
    assert not res.keep and not res.overflow


def test_judge_score_and_calibration():
    assert judge_score({"relevant": "yes", "confidence": 80}) == 0.8
    assert judge_score({"relevant": "no", "confidence": 80}) == pytest.approx(0.2)
    best = calibrate([(0.9, True), (0.8, True), (0.7, False), (0.3, False), (0.65, True)])
    assert best["threshold"] == 0.65 and best["recall"] == 1.0


def test_summarise_drops_non_verbatim_passages():
    summary, passages, dropped = summarise({"title": "t", "text": PAPER}, FakeLLM())
    assert passages == ["43 of 60 tested clients execute instructions embedded in tool metadata"]
    assert dropped == 1 and summary


# -- propose / costs --------------------------------------------------------

def test_propose_request_shape(cfg):
    send = make_sender(lambda p: [])
    notes = [{"work_id": "w1", "source": "arxiv", "title": "T", "summary": "S", "key_passages": json.dumps(["p1"])}]
    out = propose(topic(cfg), [], notes, "claude-sonnet-5-5", Budget(1.0), send)
    assert json.loads(out) == {"patches": []}
    params = send.sent[0]
    assert "tools" not in params
    assert params["output_config"]["format"]["schema"] == PATCH_SCHEMA
    assert params["fallbacks"] == "default" and params["betas"] == ["server-side-fallback-2026-07-01"]
    assert "w1" in params["messages"][0]["content"]


def test_propose_skips_empty_and_handles_refusal(cfg):
    send = make_sender(lambda p: [{"page": "x"}], stop="refusal")
    assert propose(topic(cfg), [], [], "m", Budget(1.0), send) == '{"patches": []}' and not send.sent
    notes = [{"work_id": "w1", "source": "hn", "title": "T", "summary": "S", "key_passages": "[]"}]
    assert propose(topic(cfg), [], notes, "claude-sonnet-5-5", Budget(1.0), send) == '{"patches": []}'


def test_budget():
    assert call_cost("claude-sonnet-5-5", {"input_tokens": 1_000_000, "output_tokens": 100_000}) == pytest.approx(3.0)
    assert call_cost("unknown-model", {"output_tokens": 1_000_000}) >= 20
    b = Budget(0.01)
    b.add("x", "claude-sonnet-5-5", {"input_tokens": 10_000})
    with pytest.raises(BudgetExceeded):
        b.check("next")


# -- full cycle -------------------------------------------------------------

def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".gitignore").write_text("data/\nraw/\n")
    (tmp_path / "wiki" / "pages").mkdir(parents=True)
    (tmp_path / "wiki" / "pages" / ".gitkeep").write_text("")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "t@t")
    git(tmp_path, "config", "user.name", "t")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def seed(store, text=PAPER, sid="2601.01234"):
    item = Item(source="arxiv", source_id=sid, url=f"https://arxiv.org/abs/{sid}", title="Prompt injection in MCP",
                text=text, topic="agent-security")
    store.add_item(item)
    return item


def claim_patch(params, claim="Most tested MCP clients run instructions hidden in tool metadata.", supersedes=None):
    content = params["messages"][0]["content"]
    wid = content.split('work_id="')[1].split('"')[0]
    return [{"page": "agent-security/prompt-injection.md", "section": "Findings", "claim": claim,
             "evidence": "43 of 60 tested clients execute instructions embedded in tool metadata",
             "work_id": wid, "volatility": "medium", "supersedes": supersedes}]


def cycle(cfg, repo, store, send, minute=0):
    return run_cycle(cfg, repo, store, FakeLLM(), send, lambda b: Yes(), fetch=False,
                     now=datetime(2026, 12, 20, 9, minute, tzinfo=timezone.utc))


def test_run_cycle_commits_to_run_branch_only(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    seed(store)
    report = cycle(cfg, repo, store, make_sender(claim_patch))
    assert report.status == "ok" and report.branch == "run/2026-12-20-0900"
    assert report.stats["topics"]["agent-security"]["accepted"] == 1
    assert report.cost_usd > 0
    # main is untouched; the branch carries the page, claims sidecar and digest
    assert not (repo / "wiki" / "pages" / "agent-security").exists()
    files = git(repo, "ls-tree", "-r", "--name-only", report.branch).split()
    assert "wiki/pages/agent-security/prompt-injection.md" in files
    assert "wiki/claims.jsonl" in files and "digests/2026-12-20-0900.md" in files
    assert git(repo, "worktree", "list").count("\n") == 1   # temp worktree removed
    assert not (repo / "data" / "pkd.lock").exists()


def test_run_without_changes_leaves_no_branch(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    report = cycle(cfg, repo, store, make_sender(lambda p: []))
    assert report.status == "ok" and report.branch is None
    assert open_run_branches(repo) == []


def test_review_backpressure_skips_run(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    for i in range(cfg.run.max_open_runs):
        seed(store, PAPER + f" Variant number {i} adds unrelated filler words to stay distinct {i}.", sid=f"2601.0{i}000")
        assert cycle(cfg, repo, store, make_sender(claim_patch), minute=i).branch
    report = cycle(cfg, repo, store, make_sender(claim_patch), minute=59)
    assert report.status == "skipped" and "await review" in report.stats["reason"]


def test_rejected_run_is_reconciled(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    seed(store)
    first = cycle(cfg, repo, store, make_sender(claim_patch))
    cid = store.db.execute("SELECT claim_id FROM claims").fetchone()[0]
    git(repo, "branch", "-D", first.branch)          # Harris rejects the run
    cycle(cfg, repo, store, make_sender(lambda p: []), minute=1)
    assert store.get_claim(cid)["status"] == "rejected"


def test_merged_run_then_supersede(cfg, repo):
    store = Store(repo / "data" / "pkd.sqlite")
    seed(store)
    first = cycle(cfg, repo, store, make_sender(claim_patch))
    git(repo, "merge", "-q", "--ff-only", first.branch)
    old = store.db.execute("SELECT claim_id FROM claims").fetchone()[0]
    seed(store, PAPER + " A follow-up replication confirms the same rate across new clients and versions.", sid="2602.00002")
    send = make_sender(lambda p: claim_patch(p, "About 72% of tested MCP clients obey tool-metadata instructions.", old))
    second = cycle(cfg, repo, store, send, minute=5)
    assert second.stats["topics"]["agent-security"]["accepted"] == 1
    page = git(repo, "show", f"{second.branch}:wiki/pages/agent-security/prompt-injection.md")
    assert "~~Most tested MCP clients" in page
    assert "Replaced" in git(repo, "show", f"{second.branch}:digests/2026-12-20-0905.md")


def test_lock_blocks_concurrent_runs(tmp_path):
    with Lock(tmp_path / "l", 60):
        with pytest.raises(RunLocked):
            with Lock(tmp_path / "l", 60):
                pass
    stale = tmp_path / "stale"
    stale.write_text("1")
    import os, time
    os.utime(stale, (time.time() - 1000, time.time() - 1000))
    with Lock(stale, 60):
        pass
