# PKD design proposal (v2, after red team)

> Source: Harris's improved proposal, 2026-12-20. Kept close to the original wording; edits are layout only.

**In one line:** a local wiki for each topic. It fetches new research every week, filters out the noise, and writes only claims it can trace back to a source. Facts that newer evidence replaces are marked as replaced. Coding agents can read it, but can't change it.

## Core principle: Claude is an untrusted proposer

The original design trusted Claude to edit the wiki and check its own work. Now Claude only *suggests* changes; other things decide what gets in.

| Who decides | How |
|---|---|
| Deterministic code | Checks patch format, which files it may touch, and that each evidence quote matches its source |
| A different model | Checks that each quote actually supports its claim |
| Harris | Merges the weekly changes, like a pull request |

This fixes four red-team findings: code planted through repo hooks, Claude grading its own work, claims stored twice and drifting, and risky auto-supersession. It also cuts cost.

## Pipeline

```
FETCH ─► STORE ─► FILTER ─► SUMMARISE ─► PROPOSE ─► VERIFY ─► APPLY ─► LINT ─► YOU MERGE ─► SERVE
arXiv/HN  SQLite   embed +   local LLM   Claude     span +    Python   100%    run branch   stdio MCP
(YT opt)  by ID    rerank    per item    JSON patch entail    to pages struct              read-only
```

| Stage | Design |
|---|---|
| Fetch | Separate query set per source and topic, plus arXiv categories. Each fetch overlaps the last by 10–14 days and records a cursor. HN needs a minimum points score. YouTube optional: home IP only, rejects too-short transcripts, falls back to local Whisper. |
| Store | Dedup by source ID + version, then canonical URL, then normalised hash, then near-duplicate check. Each item gets a `work_id`, a licence field and a fetch-attempt log. `raw/` is kept out of git. |
| Filter | Embedding pre-filter, then reranker or yes/no probability at temperature 0. Calibrated threshold plus a cap; empty weeks allowed. Overflow list. Accuracy measured against items Harris has labelled. |
| Summarise | Local model summarises each item, keeping key passages verbatim, so Claude reads short notes, not whole papers. |
| Propose | Claude (Sonnet, `--bare`, API key, no tools) returns JSON patches. Each patch = a claim + an evidence quote from the raw text. |
| Verify | Evidence quote fuzzy-matched to raw text, then a separate model (e.g. MiniCheck) checks the claim follows. Each source marked fully / partly / not covered. |
| Apply | Python writes only to `wiki/pages/**`, on a branch for that run. |
| Lint | Structure checked on every page; touched pages checked in full; others come due by how fast their facts change. |
| Merge | Harris reviews the run branch as a diff. Review queue is priority-sorted and throttles ingest when it backs up. |
| Serve | MCP over stdio, read-only, from the last reviewed commit only. Excerpts tagged untrusted, `raw/` never served, each project opts in. |

## Knowledge model

| Part | Design |
|---|---|
| Pages | OKF markdown, flat generated frontmatter, pinned `okf_version` |
| Claims | Marked inline with a block ID or footnote; data in a SQLite / `claims.jsonl` sidecar |
| Confidence | Rule-based tiers: distinct origins, source-type rank, per-claim volatility that sets `stale_after` |
| Supersession | Fixed rules only. Old claim kept, linked, marked `deprecated` + `superseded_by`; dependent pages flagged. 10% audited. |
| Relations | Typed links (`uses`, `contradicts`) under `x-` keys (OKF only supports `superseded_by` natively) |
| Retrieval | `index.md` + following links 2–3 hops in v1; hybrid search once a topic passes 150 pages |

## Models and cost

| Job | Model |
|---|---|
| Filtering, summarising | Local: reranker + Gemma 4 E4B (Q4) |
| Claim checks | MiniCheck or Haiku (calls under 100k tokens, Batch API) |
| Proposing changes | Sonnet; Opus only on opt-in |
| Cost control | `--max-budget-usd` per run, real cost logged; expect ~$0.5–0.8/week |

## Running it

| Area | Design |
|---|---|
| Schedule | Starts at logon/unlock, catches up missed runs. Cursor, lockfile, 2-hour limit, AC power only, GPU check first, visible failures. |
| Auth | Console API key, never the subscription |
| Repo | Private. Raw files out of git, referenced by URL + hash |

## Consumers

- **Harris:** a digest showing only what changed or was replaced; nothing on quiet weeks.
- **Coding agents:** read-only queries over MCP (the use the research suggests sticks).

## v1 scope

| v1 | Later | Not doing |
|---|---|---|
| 2 topics (MCP servers, agent security) | 5 more topics | Multiple users |
| arXiv + HN | YouTube, RSS | Cloud hosting |
| Claims, verification, supersession | Decay curves | A graph database (see OPEN-QUESTIONS: Graph RAG) |
| CLI + read-only MCP | Dashboard UI | Auto-merging |

Full topic list (v1 + later): agent orchestration and domain subagents; LLM-as-judge and distillation; voice models; agent evals, latency, inference, debugging; agent security and guardrails; MCP servers; agent harnesses, execution loops, bridging; daily HN on these interests.

## Success metrics

| Metric | Target |
|---|---|
| Claims passing quote match + support check | 100% before merge |
| Human spot-checks | ~60/month, stratified, with confidence intervals |
| Omissions, reversals, review backlog age | Tracked every run |
| Cost and wall time per run | Logged; target set after a dry run |

## Positioning

ARA already fetches and builds a wiki; OpenWiki tracks stale claims, but for code. PKD's angle: a local, OKF-compatible topic wiki with tracked claims, served read-only to coding agents. Credit v2, OpenWiki and Graphiti for borrowed ideas.

## Questions to test first

1. Does a reranker filter better than E4B on 50–100 labelled items?
2. Does fuzzy quote match + MiniCheck agree with Harris on 30 claims from PDFs and transcripts?
3. What are the turn count and cost of one real compile run?
