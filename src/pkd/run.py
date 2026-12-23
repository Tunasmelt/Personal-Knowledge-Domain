"""One full update cycle:
FETCH -> STORE -> FILTER -> SUMMARISE -> PROPOSE -> VERIFY -> APPLY -> LINT -> commit to a run branch.
Harris reviews and merges the run branch; nothing reaches main (or the MCP server) without that."""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .apply import apply_results
from .config import Config
from .costs import Budget, BudgetExceeded
from .fetch import Getter, http_get
from .filter import filter_items, load_threshold
from .ingest import ingest
from .lint import lint_all
from .local_llm import LocalLLM
from .patch import PatchError, parse_patch
from .propose import Sender, propose
from .store import Store
from .summarise import summarise
from .verify import SupportChecker, coverage, verify_claims


class RunLocked(RuntimeError):
    pass


@dataclass
class RunReport:
    run_id: str
    status: str = "running"
    branch: str | None = None
    cost_usd: float = 0.0
    stats: dict = field(default_factory=dict)


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True).stdout


class Lock:
    """Lockfile with a staleness limit, so a crashed run can't block every later one."""

    def __init__(self, path: Path, stale_after_s: float):
        self.path, self.stale_after_s = path, stale_after_s

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and time.time() - self.path.stat().st_mtime > self.stale_after_s:
            self.path.unlink()
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            raise RunLocked(f"another run holds {self.path}") from exc
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)


def open_run_branches(repo: Path, base: str = "main") -> list[str]:
    out = git(repo, "branch", "--list", "run/*", "--no-merged", base, "--format=%(refname:short)")
    return [b for b in out.splitlines() if b]


def merged_claim_ids(repo: Path, base: str = "main") -> set[str]:
    out = subprocess.run(["git", "-C", str(repo), "show", f"{base}:wiki/claims.jsonl"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return set()
    return {json.loads(line)["claim_id"] for line in out.stdout.splitlines() if line.strip()}


def write_digest(path: Path, run_id: str, accepted: list, superseded: list, stats: dict):
    lines = [f"# Brain update {run_id}", ""]
    if accepted:
        lines += ["## New claims", ""]
        lines += [f"- **{r.claim.page}**: {r.claim.claim}" for r in accepted if not r.claim.supersedes]
        lines.append("")
    if superseded:
        lines += ["## Replaced", ""]
        lines += [f"- **{r.claim.page}**: now \"{r.claim.claim}\" (replaces `{r.claim.supersedes}`)" for r in superseded]
        lines.append("")
    lines += ["## Run", "", "```json", json.dumps(stats, indent=2, sort_keys=True), "```", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))


def run_cycle(cfg: Config, repo: Path, store: Store, llm: LocalLLM, send: Sender,
              make_checker, *, get: Getter = http_get, fetch: bool = True, base: str = "main",
              now: datetime | None = None) -> RunReport:
    now = now or datetime.now(timezone.utc)
    run_id = now.strftime("%Y-%m-%d-%H%M")
    report = RunReport(run_id)
    deadline = time.monotonic() + cfg.run.time_limit_minutes * 60
    budget = Budget(cfg.run.max_budget_usd)
    data = repo / "data"
    stats: dict = {"topics": {}, "budget_usd": cfg.run.max_budget_usd}

    def out_of_time() -> bool:
        return time.monotonic() > deadline

    with Lock(data / "pkd.lock", cfg.run.time_limit_minutes * 60):
        store.start_run(run_id)
        open_runs = open_run_branches(repo, base)
        store.reconcile(merged_claim_ids(repo, base), {b.removeprefix("run/") for b in open_runs})
        if len(open_runs) >= cfg.run.max_open_runs:
            report.status = "skipped"
            stats["reason"] = f"{len(open_runs)} run branches await review (limit {cfg.run.max_open_runs})"
            store.finish_run(run_id, report.status, None, 0.0, stats)
            report.stats = stats
            return report

        if fetch:
            yt_fallback = None
            if cfg.run.whisper_fallback:
                from .fetch.youtube import transcript_whisper
                yt_fallback = transcript_whisper
            r = ingest(cfg, store, get=get, sources=cfg.run.sources, yt_fallback=yt_fallback)
            stats["ingest"] = r.__dict__

        threshold = load_threshold(data, cfg.filter.threshold)
        checker: SupportChecker = make_checker(budget)
        branch = f"run/{run_id}"
        worktree = data / "worktrees" / run_id
        git(repo, "worktree", "add", "-q", "-b", branch, str(worktree), base)
        try:
            return _run_in_worktree(cfg, repo, store, llm, send, checker, budget, threshold, report,
                                    stats, worktree, branch, base, run_id, out_of_time)
        except Exception as exc:
            git(repo, "worktree", "remove", "--force", str(worktree), check=False)
            git(repo, "branch", "-D", branch, check=False)
            stats["error"] = repr(exc)
            store.finish_run(run_id, "failed", None, round(budget.spent, 4), stats)
            raise


def _run_in_worktree(cfg, repo, store, llm, send, checker, budget, threshold, report, stats,
                     worktree, branch, base, run_id, out_of_time) -> RunReport:
    all_accepted, all_superseded, run_claim_ids = [], [], set()
    try:
        for topic in cfg.topics.values():
            t: dict = {}
            stats["topics"][topic.slug] = t
            if out_of_time():
                t["skipped"] = "time limit"
                continue
            items = store.unfiltered_items(topic.slug)
            fr = filter_items(items, topic, cfg.filter, llm, threshold)
            for decision, group in (("keep", fr.keep), ("overflow", fr.overflow), ("drop", fr.drop)):
                for s in group:
                    store.record_filter(s.work_id, decision, s.prescore, s.score, run_id, topic.slug)
            t.update(new_items=len(items), kept=len(fr.keep), overflow=len(fr.overflow), dropped=len(fr.drop))

            by_id = {i["work_id"]: i for i in items}
            dropped_passages = 0
            for s in fr.keep:
                if out_of_time():
                    break
                if store.has_summary(s.work_id):
                    continue   # already summarised for another topic
                summary, passages, dropped = summarise(by_id[s.work_id], llm)
                dropped_passages += dropped
                if passages:
                    store.save_summary(s.work_id, summary, passages, run_id)
            t["non_verbatim_passages_dropped"] = dropped_passages

            notes = store.summaries_for_run(run_id, topic.slug)
            if not notes or out_of_time():
                continue
            existing = store.active_claims(f"{topic.slug}/")
            pages_dir = worktree / "wiki" / "pages"
            other_pages = sorted(str(p.relative_to(pages_dir)) for p in pages_dir.glob("*/*.md")
                                 if p.parent.name != topic.slug)
            try:
                raw = propose(topic, existing, notes, cfg.models.propose, budget, send, other_pages)
                parsed = parse_patch(raw, set(cfg.topics))
            except (PatchError, RuntimeError) as exc:
                t["propose_error"] = str(exc)
                continue
            results = verify_claims(parsed.claims, store, checker)
            apply_results(results, store, worktree / "wiki" / "pages", run_id)
            accepted = [r for r in results if r.accepted]
            all_accepted += accepted
            all_superseded += [r for r in accepted if r.claim.supersedes]
            run_claim_ids |= {r.claim.claim_id for r in accepted}
            t.update(
                proposed=len(parsed.claims) + len(parsed.rejected),
                rejected_format=len(parsed.rejected),
                accepted=len(accepted),
                rejected_verify=[{"claim": r.claim.claim[:80], "why": r.reasons} for r in results if not r.accepted],
                coverage=coverage(results, [n["work_id"] for n in notes]),
            )
    except BudgetExceeded as exc:
        stats["stopped"] = str(exc)

    report.cost_usd = round(budget.spent, 4)
    stats["cost_usd"] = report.cost_usd
    stats["calls"] = len(budget.calls)

    problems = lint_all(worktree / "wiki" / "pages")
    stats["lint_problems"] = problems
    if all_accepted:
        live = merged_claim_ids(repo, base) | run_claim_ids
        store.export_claims_jsonl(worktree / "wiki" / "claims.jsonl", only=live)
        store.export_graph_jsonl(worktree / "wiki" / "graph.jsonl", only=live)
        write_digest(worktree / "digests" / f"{run_id}.md", run_id, all_accepted, all_superseded, stats)
        git(worktree, "add", "-A", "wiki", "digests")
        git(worktree, "-c", "user.name=pkd", "-c", "user.email=pkd@localhost",
            "commit", "-q", "-m", f"Brain update {run_id}: {len(all_accepted)} claims")
        report.branch = branch
        report.status = "failed" if problems else "ok"
    else:
        report.status = "failed" if problems else "ok"
    git(repo, "worktree", "remove", "--force", str(worktree))
    if not all_accepted:
        git(repo, "branch", "-D", branch)
    report.stats = stats
    store.finish_run(run_id, report.status, report.branch, report.cost_usd, stats)
    return report
