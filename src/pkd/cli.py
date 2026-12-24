"""pkd command line."""
from __future__ import annotations

import argparse
import json
import sys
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
    sub.add_parser("ingest", help="fetch arXiv + HN for every topic into the local store")
    ap_apply = sub.add_parser("apply", help="verify a JSON patch file and write accepted claims")
    ap_apply.add_argument("patch", type=Path)
    sub.add_parser("lint", help="structural checks on every wiki page")
    ap_serve = sub.add_parser("serve", help="read-only MCP server over stdio")
    ap_serve.add_argument("--ref", default="main", help="reviewed git ref to serve")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    pages = root / "wiki" / "pages"

    if args.cmd == "serve":
        from .mcp_server import serve
        serve(root, args.ref)
        return 0
    if args.cmd == "lint":
        problems = lint_all(pages)
        print("\n".join(problems) or "lint: ok")
        return 1 if problems else 0

    cfg = load_config(root / "config" / "topics.yaml")
    store = Store(root / "data" / "pkd.sqlite")
    if args.cmd == "ingest":
        r = ingest(cfg, store)
        print(json.dumps(r.__dict__))
        return 1 if r.failed_queries else 0
    if args.cmd == "apply":
        parsed = parse_patch(args.patch.read_text(), set(cfg.topics))
        results = verify_claims(parsed.claims, store)
        touched = apply_results(results, store, pages)
        store.export_claims_jsonl(root / "wiki" / "claims.jsonl")
        print(json.dumps({
            "rejected_format": parsed.rejected,
            "accepted": sum(r.accepted for r in results),
            "rejected_verify": [(r.claim.claim[:60], r.reasons) for r in results if not r.accepted],
            "coverage": coverage(results, sorted({c.work_id for c in parsed.claims})),
            "pages_touched": touched,
        }, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
