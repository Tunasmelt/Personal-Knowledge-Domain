"""pkd command line."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC
from pathlib import Path

from .apply import apply_results
from .config import load_config
from .ingest import ingest
from .lint import lint_all
from .patch import parse_patch
from .store import Store
from .verify import coverage, verify_claims


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pkd")
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest", help="fetch every configured source for every topic into the local store")
    ap_apply = sub.add_parser("apply", help="verify a JSON patch file and write accepted claims")
    ap_apply.add_argument("patch", type=Path)
    sub.add_parser("lint", help="structural checks on every wiki page")
    ap_run = sub.add_parser("run", help="one full update cycle onto a run/<date> branch for review")
    ap_run.add_argument("--no-fetch", action="store_true", help="skip FETCH, use what is already stored")
    ap_run.add_argument("--checker", choices=["haiku", "minicheck"], default="haiku")
    ap_run.add_argument("--opus", action="store_true", help="propose with claude-opus-5-5 for this run")
    ap_run.add_argument("--max-budget-usd", type=float, help="override the per-run budget")
    ap_run.add_argument("--force", action="store_true", help="run even on battery or without the local model server")
    ap_cal = sub.add_parser("filter-calibrate", help="fit the filter threshold to your labels")
    ap_cal.add_argument("labels", type=Path, help='JSONL lines: {"work_id": "...", "relevant": true}')
    ap_daily = sub.add_parser("daily", help="fetch Hacker News and write today's digest (no wiki changes)")
    ap_daily.add_argument("--no-fetch", action="store_true")
    ap_sched = sub.add_parser("schedule", help="write scheduler files for the daily digest and weekly run")
    ap_sched.add_argument("--os", choices=["windows", "macos", "linux"], help="default: this machine")
    ap_sched.add_argument("--out", type=Path, help="default: <root>/scheduler/")
    ap_sched.add_argument("--daily-at", default="07:30", help="HH:MM local time")
    ap_sched.add_argument("--weekly-on", default="sun", help="mon..sun")
    ap_sched.add_argument("--weekly-at", default="09:00", help="HH:MM local time")
    ap_agent = sub.add_parser("agent", help="run PKD inside a Claude session (see docs/AGENT-MODE.md)")
    ap_agent.add_argument("step", choices=["state-pull", "state-push", "plan", "fetch", "save", "collect", "import", "packet", "checks",
                                           "finish", "open-runs", "sync-runs", "daily-packet", "daily-write"])
    ap_agent.add_argument("files", nargs="*", type=Path, help="save: files holding page-fetch tool results")
    ap_agent.add_argument("--run", default=None, help="run id (default: now, YYYY-MM-DD-HHMM UTC)")
    ap_agent.add_argument("--daily", action="store_true", help="plan: Hacker News only, last day")
    ap_agent.add_argument("--file", type=Path, help="import / daily-write input file")
    ap_agent.add_argument("--message", default="pkd state", help="state-push commit message")
    ap_agent.add_argument("--base", default="origin/main")
    ap_site = sub.add_parser("site", help="write the browsable wiki page and its data from the pushed branches")
    ap_site.add_argument("--out", type=Path, help="default: <root>/data/site")
    ap_site.add_argument("--base", default="origin/main", help="reviewed git ref")
    ap_serve = sub.add_parser("serve", help="read-only MCP server over stdio")
    ap_serve.add_argument("--ref", default="main", help="reviewed git ref to serve")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    pages = root / "wiki" / "pages"

    if args.cmd == "serve":
        from .mcp_server import serve
        serve(root, args.ref)
        return 0
    if args.cmd == "schedule":
        from .schedule import write_schedule
        for path in write_schedule(root, args.os, args.out, args.daily_at, args.weekly_on, args.weekly_at):
            print(path)
        return 0
    if args.cmd == "lint":
        problems = lint_all(pages)
        print("\n".join(problems) or "lint: ok")
        return 1 if problems else 0

    if args.cmd == "agent" and args.step == "state-pull":
        from .agent import state_pull
        print(json.dumps({"restored": state_pull(root)}))
        return 0

    cfg = load_config(root / "config" / "topics.yaml")
    if args.cmd == "site":
        from .site import write_site
        print(json.dumps(write_site(cfg, root, args.out or root / "data" / "site", args.base)))
        return 0
    store = Store(root / "data" / "pkd.sqlite")
    if args.cmd == "ingest":
        r = ingest(cfg, store, sources=cfg.run.sources)
        print(json.dumps(r.__dict__))
        return 1 if r.failed_queries else 0
    if args.cmd == "run":
        return _run(cfg, root, store, args)
    if args.cmd == "daily":
        from .daily import run_daily
        try:
            llm = _local_llm(cfg)
        except Exception:
            llm = None
        rep = run_daily(cfg, store, root / "data" / "digests" / "daily", llm=llm, fetch=not args.no_fetch)
        print(json.dumps({"digest": str(rep.path), "items": len(rep.picked), "ranked_by": rep.ranked_by,
                          "failed_queries": rep.failed_queries}, indent=2))
        return 1 if rep.failed_queries else 0
    if args.cmd == "agent":
        return _agent(cfg, root, store, args)
    if args.cmd == "filter-calibrate":
        return _calibrate(cfg, root, store, args.labels)
    if args.cmd == "apply":
        parsed = parse_patch(args.patch.read_text(), set(cfg.topics))
        results = verify_claims(parsed.claims, store)
        touched = apply_results(results, store, pages)
        store.export_claims_jsonl(root / "wiki" / "claims.jsonl")
        store.export_graph_jsonl(root / "wiki" / "graph.jsonl")
        print(json.dumps({
            "rejected_format": parsed.rejected,
            "accepted": sum(r.accepted for r in results),
            "rejected_verify": [(r.claim.claim[:60], r.reasons) for r in results if not r.accepted],
            "coverage": coverage(results, sorted({c.work_id for c in parsed.claims})),
            "pages_touched": touched,
        }, indent=2))
        return 0
    return 2


def _agent(cfg, root, store, args) -> int:
    from datetime import datetime

    from . import agent, gather

    run_id = args.run or datetime.now(UTC).strftime("%Y-%m-%d-%H%M")
    wd = agent.work_dir(root, run_id)
    wd.mkdir(parents=True, exist_ok=True)

    def dump(name, obj):
        (wd / name).write_text(json.dumps(obj, indent=2))
        return str(wd / name)

    def load(name):
        return json.loads((wd / name).read_text())

    step = args.step
    if step == "state-push":
        print(json.dumps({"state_commit": agent.state_push(root, args.message)}))
        return 0
    if step == "plan":
        sources = ("hn",) if args.daily else tuple(s for s in cfg.run.sources)
        tasks = agent.fetch_plan(cfg, store, sources, hn_hours=cfg.daily.hn_lookback_hours if args.daily else None)
        print(json.dumps({"run": run_id, "plan": dump("plan.json", tasks), "tasks": len(tasks)}))
        return 0
    if step == "fetch":
        tasks = load("plan.json")
        rep = gather.fetch_direct(cfg, store, tasks, wd)
        print(json.dumps({**rep, **gather.todo(cfg, store, tasks, wd), "todo": str(wd / "todo.json")}, indent=2))
        return 0
    if step == "save":
        tasks = load("plan.json")
        bad = 0
        for f in args.files:
            try:
                print(json.dumps({"file": f.name, **gather.save_results(tasks, wd, f.read_text())}))
            except (OSError, ValueError) as exc:
                bad += 1
                print(json.dumps({"file": f.name, "unreadable": str(exc)[:200]}))
        print(json.dumps(gather.todo(cfg, store, tasks, wd), indent=2))
        return 1 if bad or not args.files else 0
    if step == "collect":
        lines, rep = gather.collect(cfg, store, load("plan.json"), wd)
        (wd / "records.jsonl").write_text("\n".join(lines) + "\n")
        print(json.dumps(rep, indent=2))
        return 0
    if step == "import":
        path = args.file or wd / "records.jsonl"
        rep = agent.import_records(cfg, store, path.read_text().splitlines(), load("plan.json"))
        print(json.dumps(rep, indent=2))
        return 1 if rep["bad_lines"] else 0
    if step == "packet":
        open_runs = agent.open_runs_remote(root, args.base)
        store.reconcile(agent.merged_claim_ids(root, args.base), {b.removeprefix("run/") for b in open_runs})
        if len(open_runs) >= cfg.run.max_open_runs:
            print(json.dumps({"skip": f"{len(open_runs)} run branches await review", "open": open_runs}))
            return 5
        pk = agent.build_packet(cfg, store, root, run_id, args.base)
        print(json.dumps({"run": run_id, "packet": dump("packet.json", pk),
                          "items": sum(len(t["items"]) for t in pk["topics"]), "open_runs": open_runs}))
        return 0
    if step == "checks":
        todo = agent.check_todo(cfg, load("proposal.json"))
        print(json.dumps({"checks": dump("checks_todo.json", todo), "pairs": len(todo)}))
        return 0
    if step == "finish":
        verdicts = load("verdicts.json") if (wd / "verdicts.json").exists() else {}
        rep = agent.finish(cfg, store, root, run_id, load("proposal.json"), verdicts, args.base)
        print(json.dumps(rep, indent=2))
        return 0 if rep["status"] == "ok" else 1
    if step == "open-runs":
        print(json.dumps(agent.open_runs_remote(root, args.base)))
        return 0
    if step == "sync-runs":
        rep = agent.sync_runs(root, args.base)
        print(json.dumps(rep, indent=2))
        return 1 if any(r["status"] == "needs a person" for r in rep) else 0
    if step == "daily-packet":
        print(json.dumps({"packet": dump("daily_packet.json", agent.daily_packet(cfg, store))}))
        return 0
    if step == "daily-write":
        picks = json.loads((args.file or wd / "daily_picks.json").read_text())
        path = agent.daily_write(cfg, store, root / "data" / "digests" / "daily", picks)
        print(json.dumps({"digest": str(path)}))
        return 0
    return 2


def _local_llm(cfg):
    from .local_llm import LocalLLM
    return LocalLLM(cfg.models.local_url, cfg.models.embed, cfg.models.local_llm)


def _run(cfg, root, store, args) -> int:
    import dataclasses

    from .checker import HaikuChecker, MiniCheckChecker
    from .propose import anthropic_sender
    from .run import RunLocked, run_cycle

    if args.opus:
        cfg = dataclasses.replace(cfg, models=dataclasses.replace(cfg.models, propose="claude-opus-5-5"))
    if args.max_budget_usd is not None:
        cfg = dataclasses.replace(cfg, run=dataclasses.replace(cfg.run, max_budget_usd=args.max_budget_usd))
    from .preflight import preflight

    blocking, warnings = preflight(cfg.models.local_url)
    for w in warnings:
        print(f"pkd run: warning: {w}", file=sys.stderr)
    if blocking and not args.force:
        print(f"pkd run: not running: {'; '.join(blocking)} (use --force to override)", file=sys.stderr)
        return 4
    if args.checker == "haiku":
        make_checker = lambda budget: HaikuChecker(cfg.models.check, budget)
    else:
        make_checker = lambda budget: MiniCheckChecker()
    try:
        report = run_cycle(cfg, root, store, _local_llm(cfg), anthropic_sender(), make_checker,
                           fetch=not args.no_fetch)
    except RunLocked as exc:
        print(f"pkd run: {exc}", file=sys.stderr)
        return 3
    print(json.dumps({"run_id": report.run_id, "status": report.status, "branch": report.branch,
                      "cost_usd": report.cost_usd, "stats": report.stats}, indent=2))
    return 0 if report.status in ("ok", "skipped") else 1


def _calibrate(cfg, root, store, labels_path: Path) -> int:
    from .filter import JUDGE_PROMPT, JUDGE_SCHEMA, calibrate, judge_score

    llm = _local_llm(cfg)
    pairs = []
    for line in labels_path.read_text().splitlines():
        if not line.strip():
            continue
        lab = json.loads(line)
        item = store.get_item(lab["work_id"])
        if item is None:
            continue
        topic = cfg.topics[item["topic"]]
        ans = llm.generate_json(JUDGE_PROMPT.format(title=topic.title, description=topic.description,
                                                    item_title=item["title"], item_text=item["text"][:6000]),
                                JUDGE_SCHEMA)
        pairs.append((judge_score(ans), bool(lab["relevant"])))
    best = calibrate(pairs)
    out = root / "data" / "filter_threshold.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(best, indent=2))
    print(json.dumps(best, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
