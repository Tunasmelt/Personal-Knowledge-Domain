# Personal Knowledge Domain (PKD)

A self-updating personal AI brain: a local, source-backed wiki for each topic Harris follows. It fetches new research on a schedule, filters the noise, writes only claims it can trace to a source, marks replaced facts as superseded, and serves the result read-only to coding agents over MCP.

Design: [docs/PROPOSAL.md](docs/PROPOSAL.md) · Setup and scheduling: [docs/RUNNING.md](docs/RUNNING.md) · Open questions: [docs/OPEN-QUESTIONS.md](docs/OPEN-QUESTIONS.md)

## Status (v1)

| Stage | State |
|---|---|
| Fetch (arXiv, HN) with per-topic queries, cursors, 12-day overlap, HN min points | done |
| Store: SQLite, dedup by source id+version → canonical URL → normalised hash → near-duplicate; per-query fetch log | done |
| Filter: embedding pre-filter + local yes/no judge (temp 0), threshold, cap, overflow, calibration on your labels | done |
| Summarise: local model; key passages kept only if verbatim in the source | done |
| Propose: Sonnet via API, no tools, structured JSON patches, per-run budget | done |
| Verify: patch schema + path allowlist, fuzzy quote match, independent checker (Haiku, or local MiniCheck) | done |
| Apply to `wiki/pages/**` with block-id claims, `claims.jsonl` sidecar, rule-based supersession | done |
| Lint (structure) | done |
| Run loop: preflight (AC, Ollama, GPU), lockfile, time limit, run branch via worktree, digest, review backpressure, reconcile rejected runs | done |
| Scheduler | OS scheduler, see [docs/RUNNING.md](docs/RUNNING.md) |
| Graph RAG | waiting on spec |
| Serve: read-only stdio MCP from a reviewed git ref | done |

## Use

```bash
pip install -e ".[dev]"
pkd run                    # one full update cycle onto a run/<date> branch for review
pkd ingest                 # fetch arXiv + HN for every topic into data/pkd.sqlite (git-ignored)
pkd filter-calibrate labels.jsonl
pkd apply patch.json       # verify a proposed patch and write accepted claims
pkd lint
pkd serve --ref main       # read-only MCP over stdio, serving only committed pages
pytest
```

Add to a coding agent (opt-in per project), e.g. in `.mcp.json`:

```json
{ "mcpServers": { "pkd": { "command": "pkd", "args": ["--root", "/path/to/Personal-Knowledge-Domain", "serve"] } } }
```

## Layout

```
config/topics.yaml     topics and per-source query sets (v1: mcp-servers, agent-security)
src/pkd/               pipeline code
wiki/pages/<topic>/    generated pages (only place the pipeline writes)
wiki/claims.jsonl      claim sidecar exported from SQLite
raw/, data/            fetched sources and the store, never committed
```
