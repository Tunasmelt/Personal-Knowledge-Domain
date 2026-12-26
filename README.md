# Personal Knowledge Domain (PKD)

A self-updating personal AI brain: a local, source-backed wiki for each topic Harris follows. It fetches new research on a schedule, filters the noise, writes only claims it can trace to a source, marks replaced facts as superseded, and serves the result read-only to coding agents over MCP.

Design: [docs/PROPOSAL.md](docs/PROPOSAL.md) · Run it in Claude cloud sessions: [docs/AGENT-MODE.md](docs/AGENT-MODE.md) · Run it on your own machine: [docs/RUNNING.md](docs/RUNNING.md) · Open questions: [docs/OPEN-QUESTIONS.md](docs/OPEN-QUESTIONS.md)

## Status

| Stage | State |
|---|---|
| Fetch: arXiv, Hacker News, RSS/Atom article feeds, YouTube transcripts (optional local Whisper fallback); per-topic queries, cursors, 12-day overlap | done |
| Topics: the first 7 (orchestration, judge/distillation, voice, evals/inference, security, MCP, harnesses) plus 7 more (agent memory, retrieval and knowledge graphs, small/local models, coding agents, post-training/RL, browser/computer use, human oversight) | done |
| Store: SQLite, dedup by source id+version → canonical URL → normalised hash → near-duplicate; per-query fetch log | done |
| Filter: embedding pre-filter + local yes/no judge (temp 0), threshold, cap, overflow, calibration on your labels | done |
| Summarise: local model; key passages kept only if verbatim in the source | done |
| Propose: Sonnet via API, no tools, structured JSON patches, per-run budget | done |
| Verify: patch schema + path allowlist, fuzzy quote match, independent checker (Haiku, or local MiniCheck) | done |
| Apply to `wiki/pages/**` with block-id claims, `claims.jsonl` sidecar, rule-based supersession | done |
| Lint (structure) | done |
| Run loop: preflight (AC, Ollama, GPU), lockfile, time limit, run branch via worktree, digest, review backpressure, reconcile rejected runs | done |
| Daily Hacker News digest (`pkd daily`, no wiki changes) | done |
| Scheduler files for Windows, macOS and Linux (`pkd schedule`): daily digest + weekly run | done |
| Graph layer (light Graph RAG): typed page links proposed with claims, verified with them, stored in SQLite and page frontmatter, exported to `wiki/graph.jsonl` | done |
| Serve: read-only stdio MCP from a reviewed git ref; BM25 search expanded along page links, `related` tool | done |
| Agent mode: daily digest and weekly run as scheduled Claude cloud sessions; sources fetched directly or through a free page-fetch connector, Claude proposes, a blind subagent checks, pkd verifies quotes, each run opens a PR; state kept on the `pkd-state` branch | done |
| Browse: `pkd site` builds a page with a map of topics and pages, claims with quotes, a review view, daily picks and run history; refreshed as a private Claude artifact after each run | done |
| Not built: confidence decay curves, a graph database | later, if needed |

## Use

```bash
pip install -e ".[dev]"
pkd run                    # one full update cycle onto a run/<date> branch for review
pkd daily                  # Hacker News digest -> data/digests/daily/<date>.md
pkd schedule               # write scheduler files for daily + weekly (installs nothing)
pkd ingest                 # fetch every source for every topic into data/pkd.sqlite (git-ignored)
pkd filter-calibrate labels.jsonl
pkd apply patch.json       # verify a proposed patch and write accepted claims
pkd lint
pkd site                   # browsable wiki page + data -> data/site/
pkd serve --ref main       # read-only MCP over stdio, serving only committed pages
pytest
```

Add to a coding agent (opt-in per project), e.g. in `.mcp.json`:

```json
{ "mcpServers": { "pkd": { "command": "pkd", "args": ["--root", "/path/to/Personal-Knowledge-Domain", "serve"] } } }
```

## Layout

```
config/topics.yaml     14 topics with arXiv/HN queries, YouTube channels and RSS feeds
src/pkd/               pipeline code
wiki/pages/<topic>/    generated pages (only place the pipeline writes)
wiki/claims.jsonl      claim sidecar exported from SQLite
wiki/graph.jsonl       page links (src, type, dst, justifying claim)
raw/, data/            fetched sources and the store, never committed
```

## The graph layer

Each proposed claim may carry up to 5 typed links from its page to another page: `uses`, `part_of`,
`extends`, `contradicts`, `alternative_to`, `related_to`. A link is kept only when its claim passes
verification and the target page exists, so every edge is backed by a sourced claim and is reviewed
with the run branch. Links appear in the page's `x-relations` frontmatter and a `## Related` section
of `[[wikilinks]]` (Obsidian-compatible). The MCP server reads them from the committed pages, adds the
inverse edges, and uses them two ways: `related(page, hops)` walks the graph, and `search(query, hops)`
adds the linked neighbours of the best keyword hits at a discounted score, showing the path it took.
This is the light version of Graph RAG; no graph database is needed at this size.
