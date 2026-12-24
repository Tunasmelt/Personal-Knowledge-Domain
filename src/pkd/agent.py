"""AGENT MODE: run PKD inside a Claude session instead of on a local machine.

Where the local pipeline uses HTTP fetchers, Ollama and API calls, agent mode splits the work:

  the Claude session          gathers sources through its connectors, judges relevance, proposes patches
  a blind checker (subagent)  sees only claim + quote pairs and answers supported / unsupported
  pkd (this module)           everything deterministic: what to fetch, dedup, quote matching against the
                              stored source text, path allowlist, applying, lint, the run branch, state

Claude stays an untrusted proposer: every claim still needs its quote in the stored source text and a
"supported" verdict from a checker that never saw the proposal. Sources are imported from connector
records through fixed field mappings, so pkd, not the session, decides what text gets stored.

State lives on an orphan git branch (`pkd-state`: the SQLite store and daily digests) because cloud
containers don't keep files between runs. Work files for one run go to data/agent/<run_id>/."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .apply import apply_results
from .config import Config
from .lint import lint_all
from .models import Item
from .patch import parse_patch
from .run import git, merged_claim_ids, write_digest
from .store import Store, now_iso
from .verify import coverage, verify_claims

STATE_BRANCH = "pkd-state"
TEXT_LIMIT = 12000           # characters of each source shown to the session
KINDS = ("arxiv_paper", "hn_story", "youtube_video", "page")


def work_dir(root: Path, run_id: str) -> Path:
    return root / "data" / "agent" / run_id


# -- state ------------------------------------------------------------------

def state_pull(root: Path, remote: str = "origin") -> bool:
    """Restore data/pkd.sqlite and data/digests from the state branch. False on first run."""
    r = subprocess.run(["git", "-C", str(root), "fetch", "-q", remote,
                        f"+refs/heads/{STATE_BRANCH}:refs/remotes/{remote}/{STATE_BRANCH}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return False
    ref = f"{remote}/{STATE_BRANCH}"
    data = root / "data"
    data.mkdir(exist_ok=True)
    for path in git(root, "ls-tree", "-r", "--name-only", ref).splitlines():
        out = data / path
        out.parent.mkdir(parents=True, exist_ok=True)
        blob = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{path}"], capture_output=True, check=True)
        out.write_bytes(blob.stdout)
    return True


def state_push(root: Path, message: str, remote: str = "origin") -> str:
    """Commit data/pkd.sqlite and data/digests to the state branch and push it."""
    wt = root / "data" / "state-worktree"
    shutil.rmtree(wt, ignore_errors=True)
    git(root, "worktree", "prune")
    has_remote = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "-q",
                                 f"refs/remotes/{remote}/{STATE_BRANCH}"], capture_output=True).returncode == 0
    if has_remote:
        git(root, "worktree", "add", "-q", "-B", STATE_BRANCH, str(wt), f"{remote}/{STATE_BRANCH}")
    else:
        git(root, "worktree", "add", "-q", "--detach", str(wt))
        git(wt, "checkout", "-q", "--orphan", STATE_BRANCH)
        git(wt, "rm", "-rqf", ".")
    try:
        shutil.copy2(root / "data" / "pkd.sqlite", wt / "pkd.sqlite")
        if (root / "data" / "digests").exists():
            shutil.copytree(root / "data" / "digests", wt / "digests", dirs_exist_ok=True)
        (wt / "README.md").write_text("PKD state for cloud runs (SQLite store and daily digests). "
                                      "Written by `pkd state push`; do not merge into main.\n")
        git(wt, "add", "-A")
        if git(wt, "status", "--porcelain").strip():
            git(wt, "-c", "user.name=pkd", "-c", "user.email=pkd@localhost", "commit", "-q", "-m", message)
        git(wt, "push", "-q", remote, f"HEAD:refs/heads/{STATE_BRANCH}")
        return git(wt, "rev-parse", "HEAD").strip()
    finally:
        git(root, "worktree", "remove", "--force", str(wt), check=False)


# -- fetch plan ---------------------------------------------------------------

def _since(store: Store, source: str, topic: str, overlap_days: int, default_days: int = 14) -> datetime:
    cur = store.get_cursor(source, topic)
    if cur:
        return datetime.fromisoformat(cur) - timedelta(days=overlap_days)
    return datetime.now(UTC) - timedelta(days=default_days)


def fetch_plan(cfg: Config, store: Store, sources: tuple[str, ...], hn_hours: int | None = None,
               now: datetime | None = None) -> list[dict]:
    """One task per (source, topic, query). Each says which connector call to make and how to import it."""
    now = now or datetime.now(UTC)
    tasks = []
    for t in cfg.topics.values():
        for source in sources:
            if hn_hours is not None and source == "hn":
                since = now - timedelta(hours=hn_hours)
            else:
                since = _since(store, source, t.slug, cfg.overlap_days)
            queries = {"arxiv": t.arxiv_queries, "hn": t.hn_queries,
                       "youtube": t.youtube_channels, "rss": t.rss_feeds}[source]
            for q in queries:
                tid = hashlib.sha1(f"{source}|{t.slug}|{q}".encode()).hexdigest()[:10]
                task = {"task_id": tid, "source": source, "topic": t.slug, "query": q,
                        "since": since.isoformat(timespec="seconds")}
                if source == "arxiv":
                    cats = " OR ".join(f"cat:{c}" for c in t.arxiv_categories)
                    date = f"submittedDate:[{since:%Y%m%d%H%M} TO {now:%Y%m%d%H%M}]"
                    query = f"({q}) AND ({cats}) AND {date}" if cats else f"({q}) AND {date}"
                    task["call"] = {"provider": "arxiv-org", "capability": "papers/search_papers",
                                    "options": {"query": query, "max_results": 25, "sort_by": "submittedDate"}}
                    task["import_kind"] = "arxiv_paper"
                    task["record"] = "each entry of `papers`, as returned"
                elif source == "hn":
                    task["call"] = {"provider": "news-ycombinator-com", "capability": "posts/search",
                                    "options": {"query": q, "type": "story", "min_points": cfg.hn_min_points,
                                                "since": int(since.timestamp()), "hits_per_page": 30}}
                    task["import_kind"] = "hn_story"
                    task["record"] = ('{"hit": <each entry of `hits`>, "article": <markdown of firecrawl_scrape '
                                      'on hit.url, only for hits worth reading; omit otherwise>}')
                elif source == "youtube":
                    task["call"] = {"provider": "youtube-com", "capability": "videos/channel_videos",
                                    "options": {"channel": q}}
                    task["then"] = {"provider": "youtube-com", "capability": "videos/video_transcript",
                                    "options": {"video_id": "<id>", "text_only": True},
                                    "only": f"videos published since {since.date()}"}
                    task["import_kind"] = "youtube_video"
                    task["record"] = ('{"video_id": ..., "title": ..., "published_at": ..., '
                                      '"full_text": <transcript full_text, as returned>}')
                else:
                    task["call"] = {"tool": "firecrawl_scrape", "url": q, "formats": ["rawHtml"]}
                    task["then"] = {"tool": "firecrawl_scrape", "formats": ["markdown"],
                                    "only": f"feed entries published since {since.date()}"}
                    task["import_kind"] = "page"
                    task["record"] = '{"url": ..., "title": ..., "published": ..., "markdown": <as returned>}'
                tasks.append(task)
    return tasks


# -- import -------------------------------------------------------------------

def record_to_item(kind: str, rec: dict, topic: str, min_points: int = 0) -> Item | None:
    """Fixed mapping from a connector record to an Item. None when the record has no usable text."""
    if kind == "arxiv_paper":
        aid = rec.get("arxiv_id") or ""
        text = " ".join((rec.get("summary") or "").split())
        if not aid or not text:
            return None
        ver = rec.get("version")
        return Item(source="arxiv", source_id=aid, version=f"v{ver}" if ver else "",
                    url=f"https://arxiv.org/abs/{aid}", title=" ".join((rec.get("title") or "").split()),
                    text=text, topic=topic, published=(rec.get("updated") or rec.get("published") or "")[:10])
    if kind == "hn_story":
        hit = rec.get("hit") or {}
        oid = str(hit.get("objectID") or hit.get("id") or "")
        points = hit.get("points") or 0
        if not oid or points < min_points:
            return None
        title = hit.get("title") or hit.get("story_title") or ""
        text = (rec.get("article") or "").strip() or (hit.get("story_text") or "").strip()
        if len(text.split()) < 40:
            return None   # a bare headline can't carry a sourced claim
        return Item(source="hn", source_id=oid, url=hit.get("url") or f"https://news.ycombinator.com/item?id={oid}",
                    title=title, text=text, topic=topic, published=(hit.get("created_at") or "")[:10], points=points)
    if kind == "youtube_video":
        vid = rec.get("video_id") or ""
        text = " ".join((rec.get("full_text") or "").split())
        if not vid or len(text.split()) < 300:
            return None
        return Item(source="youtube", source_id=vid, url=f"https://www.youtube.com/watch?v={vid}",
                    title=rec.get("title") or "", text=text, topic=topic,
                    published=(rec.get("published_at") or rec.get("publish_date") or "")[:10])
    if kind == "page":
        url, text = rec.get("url") or "", (rec.get("markdown") or "").strip()
        if not url or len(text.split()) < 120:
            return None
        return Item(source="rss", source_id=hashlib.sha1(url.encode()).hexdigest()[:16], url=url,
                    title=rec.get("title") or "", text=text, topic=topic, published=(rec.get("published") or "")[:10])
    raise ValueError(f"unknown kind {kind!r}; expected one of {KINDS}")


def import_records(cfg: Config, store: Store, lines: list[str], tasks: list[dict]) -> dict:
    """Lines: {"task_id", "record"} or {"task_id", "status": "ok"|"failed", "error"?}.
    Cursors move only for (source, topic) pairs whose every task reported ok."""
    by_id = {t["task_id"]: t for t in tasks}
    report = {"inserted": 0, "duplicates": 0, "skipped": 0, "bad_lines": [], "tasks_ok": 0, "tasks_failed": 0}
    status: dict[str, str] = {}
    counts: dict[str, int] = {}
    started = now_iso()
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            task = by_id[obj["task_id"]]
        except (json.JSONDecodeError, KeyError) as exc:
            report["bad_lines"].append(f"line {n}: {exc!r}")
            continue
        if "status" in obj:
            status[task["task_id"]] = "ok" if obj["status"] == "ok" else f"failed: {obj.get('error', '')}"
            continue
        try:
            item = record_to_item(task["import_kind"], obj["record"], task["topic"], cfg.hn_min_points)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            report["bad_lines"].append(f"line {n}: {exc!r}")
            continue
        if item is None:
            report["skipped"] += 1
            continue
        _, new = store.add_item(item)
        report["inserted" if new else "duplicates"] += 1
        counts[task["task_id"]] = counts.get(task["task_id"], 0) + 1
    pairs: dict[tuple[str, str], bool] = {}
    for t in tasks:
        st = status.get(t["task_id"])
        if st is None:
            continue   # not attempted this time
        ok = st == "ok"
        report["tasks_ok" if ok else "tasks_failed"] += 1
        store.log_attempt(t["source"], t["query"], t["topic"], started, ok, counts.get(t["task_id"], 0),
                          None if ok else st)
        key = (t["source"], t["topic"])
        pairs[key] = pairs.get(key, True) and ok
    all_tasks = {(t["source"], t["topic"]) for t in tasks}
    for key, ok in pairs.items():
        attempted_all = all(status.get(t["task_id"]) for t in tasks if (t["source"], t["topic"]) == key)
        if ok and attempted_all and key in all_tasks:
            store.set_cursor(key[0], key[1], started)
    return report


# -- packet for the session ----------------------------------------------------

def build_packet(cfg: Config, store: Store, root: Path, run_id: str, base: str) -> dict:
    """Everything the session needs to filter and propose, one section per topic with new items."""
    pages = sorted(p.removeprefix("wiki/pages/") for p in
                   git(root, "ls-tree", "-r", "--name-only", base, "--", "wiki/pages/").splitlines()
                   if p.endswith(".md"))
    topics = []
    for t in cfg.topics.values():
        items = store.unfiltered_items(t.slug)
        if not items:
            continue
        topics.append({
            "topic": t.slug, "title": t.title, "scope": t.description,
            "cap": cfg.filter.cap_per_topic,
            "existing_claims": [{"claim_id": c["claim_id"], "page": c["page"], "claim": c["claim"]}
                                for c in store.active_claims(f"{t.slug}/")],
            "items": [{"work_id": i["work_id"], "source": i["source"], "title": i["title"], "url": i["url"],
                       "text": i["text"][:TEXT_LIMIT], "truncated": len(i["text"]) > TEXT_LIMIT} for i in items],
        })
    return {"run_id": run_id, "pages": pages, "topics": topics,
            "relation_types": ["uses", "part_of", "extends", "contradicts", "alternative_to", "related_to"]}


def check_todo(cfg: Config, proposal: dict) -> list[dict]:
    """Claim + quote pairs for the blind checker. Nothing else from the proposal is shown."""
    parsed = parse_patch(json.dumps({"patches": proposal.get("patches", [])}), set(cfg.topics))
    seen, out = set(), []
    for c in parsed.claims:
        key = hashlib.sha1(f"{c.claim}\0{c.evidence}".encode()).hexdigest()[:12]
        if key not in seen:
            seen.add(key)
            out.append({"id": key, "claim": c.claim, "quote": c.evidence})
    return out


class FileChecker:
    """Reads verdicts the blind checker wrote: {"<id>": "supported" | "unsupported"}."""

    def __init__(self, verdicts: dict[str, str]):
        self.verdicts = verdicts

    def check(self, claim: str, evidence: str) -> str:
        key = hashlib.sha1(f"{claim}\0{evidence}".encode()).hexdigest()[:12]
        v = self.verdicts.get(key, "unchecked")
        return v if v in ("supported", "unsupported") else "unchecked"


# -- finish ------------------------------------------------------------------

def finish(cfg: Config, store: Store, root: Path, run_id: str, proposal: dict, verdicts: dict[str, str],
           base: str = "origin/main") -> dict:
    """Record filter decisions, verify, apply on run/<run_id>, lint, commit. Returns a report.
    The caller pushes the branch and opens the pull request."""
    store.start_run(run_id)
    for d in proposal.get("filter", []):
        if d.get("decision") in ("keep", "drop", "overflow") and store.item_has_topic(d.get("work_id", ""), d.get("topic", "")):
            store.record_filter(d["work_id"], d["decision"], None, d.get("score"), run_id, d["topic"])
    parsed = parse_patch(json.dumps({"patches": proposal.get("patches", [])}), set(cfg.topics))
    branch = f"run/{run_id}"
    wt = root / "data" / "worktrees" / run_id
    git(root, "worktree", "add", "-q", "-B", branch, str(wt), base)
    stats: dict = {"mode": "agent", "checker": "blind subagent"}
    try:
        results = verify_claims(parsed.claims, store, FileChecker(verdicts))
        apply_results(results, store, wt / "wiki" / "pages", run_id)
        accepted = [r for r in results if r.accepted]
        stats.update(
            proposed=len(parsed.claims) + len(parsed.rejected),
            rejected_format=parsed.rejected,
            accepted=len(accepted),
            rejected_verify=[{"claim": r.claim.claim[:100], "why": r.reasons} for r in results if not r.accepted],
            coverage=coverage(results, sorted({c.work_id for c in parsed.claims})),
            kept=sum(1 for d in proposal.get("filter", []) if d.get("decision") == "keep"),
        )
        problems = lint_all(wt / "wiki" / "pages")
        stats["lint_problems"] = problems
        status = "failed" if problems else "ok"
        out_branch = None
        if accepted and not problems:
            live = merged_claim_ids(root, base) | {r.claim.claim_id for r in accepted}
            store.export_claims_jsonl(wt / "wiki" / "claims.jsonl", only=live)
            store.export_graph_jsonl(wt / "wiki" / "graph.jsonl", only=live)
            write_digest(wt / "digests" / f"{run_id}.md", run_id, accepted,
                         [r for r in accepted if r.claim.supersedes], stats)
            git(wt, "add", "-A", "wiki", "digests")
            git(wt, "-c", "user.name=pkd", "-c", "user.email=pkd@localhost",
                "commit", "-q", "-m", f"Brain update {run_id}: {len(accepted)} claims")
            out_branch = branch
        store.finish_run(run_id, status, out_branch, 0.0, stats)
        return {"run_id": run_id, "status": status, "branch": out_branch, "stats": stats}
    finally:
        git(root, "worktree", "remove", "--force", str(wt), check=False)
        if not git(root, "log", "-1", "--format=%s", branch, check=False).startswith("Brain update"):
            git(root, "branch", "-D", branch, check=False)


def open_runs_remote(root: Path, base: str = "origin/main", remote: str = "origin") -> list[str]:
    """Run branches on the remote that are not merged into base (awaiting Harris's review)."""
    subprocess.run(["git", "-C", str(root), "fetch", "-q", "--prune", remote,
                    f"+refs/heads/run/*:refs/remotes/{remote}/run/*"], capture_output=True)
    out = git(root, "for-each-ref", "--no-merged", base, "--format=%(refname:short)", f"refs/remotes/{remote}/run/")
    return [b.removeprefix(f"{remote}/") for b in out.splitlines() if b]


JSONL_FILES = ("wiki/claims.jsonl", "wiki/graph.jsonl")


def union_jsonl(path: str, ours: str, theirs: str) -> str:
    """Both sides of a claims/graph export are full lists (merged claims + that run's), so the right
    merge is every line from both, deduplicated and in the order the exporter writes."""
    rows = {}
    for line in (ours + "\n" + theirs).splitlines():
        if line.strip():
            d = json.loads(line)
            key = d["claim_id"] if path.endswith("claims.jsonl") else line
            rows[key] = d if path.endswith("claims.jsonl") else line
    if path.endswith("claims.jsonl"):
        ordered = sorted(rows.values(), key=lambda d: (d.get("created") or "", d["claim_id"]))
        return "".join(json.dumps(d, sort_keys=True) + "\n" for d in ordered)
    ordered = sorted(rows.values(), key=lambda ln: (lambda d: (d["src"], d["type"], d["dst"], d["claim_id"]))(json.loads(ln)))
    return "".join(ln + "\n" for ln in ordered)


def sync_runs(root: Path, base: str = "origin/main", remote: str = "origin", push: bool = True) -> list[dict]:
    """Merge base into every open run branch so each stays mergeable after another run is merged.
    Conflicts in claims.jsonl / graph.jsonl are resolved as a union; any other conflict is left
    for a person and reported."""
    git(root, "fetch", "-q", remote, f"+refs/heads/main:refs/remotes/{remote}/main")
    report = []
    for branch in open_runs_remote(root, base, remote):
        ref = f"{remote}/{branch}"
        if int(git(root, "rev-list", "--count", f"{ref}..{base}").strip() or 0) == 0:
            report.append({"branch": branch, "status": "up to date"})
            continue
        wt = root / "data" / "worktrees" / ("sync-" + branch.replace("/", "-"))
        if wt.exists():
            git(root, "worktree", "remove", "--force", str(wt), check=False)
        git(root, "worktree", "add", "-q", "-B", branch, str(wt), ref)
        try:
            ok = subprocess.run(["git", "-C", str(wt), "-c", "user.name=pkd", "-c", "user.email=pkd@localhost",
                                 "merge", "-q", "--no-edit", base], capture_output=True, text=True).returncode == 0
            if not ok:
                conflicted = git(wt, "diff", "--name-only", "--diff-filter=U").split()
                other = [f for f in conflicted if f not in JSONL_FILES]
                if other:
                    git(wt, "merge", "--abort", check=False)
                    report.append({"branch": branch, "status": "needs a person", "conflicts": other})
                    continue
                for f in conflicted:
                    ours = git(wt, "show", f":2:{f}", check=False)
                    theirs = git(wt, "show", f":3:{f}", check=False)
                    (wt / f).write_text(union_jsonl(f, ours, theirs))
                    git(wt, "add", f)
                git(wt, "-c", "user.name=pkd", "-c", "user.email=pkd@localhost", "commit", "-q", "--no-edit")
            if push:
                git(wt, "push", "-q", remote, f"HEAD:refs/heads/{branch}")
            report.append({"branch": branch, "status": "merged base" + ("" if ok else " (claims/graph unioned)")})
        finally:
            git(root, "worktree", "remove", "--force", str(wt), check=False)
    return report


# -- daily -------------------------------------------------------------------

def daily_packet(cfg: Config, store: Store, now: datetime | None = None) -> dict:
    from .daily import recent_hn
    now = now or datetime.now(UTC)
    since = (now - timedelta(hours=cfg.daily.hn_lookback_hours)).isoformat(timespec="seconds")
    topics = []
    for t in cfg.topics.values():
        rows = recent_hn(store, t.slug, since)
        if rows:
            topics.append({"topic": t.slug, "title": t.title, "scope": t.description,
                           "items": [{"work_id": r["work_id"], "title": r["title"], "url": r["url"],
                                      "points": r["points"], "text": r["text"][:1500]} for r in rows]})
    return {"date": now.date().isoformat(), "max_items": cfg.daily.max_items, "topics": topics}


def daily_write(cfg: Config, store: Store, out_dir: Path, picks: list[dict], now: datetime | None = None) -> Path:
    """picks: [{"work_id", "topic", "why"}] in the order the session ranked them."""
    from .daily import DailyReport, render
    now = now or datetime.now(UTC)
    rep = DailyReport(ranked_by="Claude, from the stored HN items")
    titles = {t.slug: t.title for t in cfg.topics.values()}
    for p in picks[: cfg.daily.max_items]:
        row = store.get_item(p.get("work_id", ""))
        if row is None or p.get("topic") not in titles or not store.item_has_topic(row["work_id"], p["topic"]):
            continue   # only items that were really fetched, under a topic they were fetched for
        rep.picked.append({"topic": p["topic"], "topic_title": titles[p["topic"]], "title": row["title"],
                           "url": row["url"], "points": row["points"], "score": None, "why": p.get("why", "")})
    out_dir.mkdir(parents=True, exist_ok=True)
    rep.path = out_dir / f"{now.date().isoformat()}.md"
    rep.path.write_text(render(rep, now))
    return rep.path
