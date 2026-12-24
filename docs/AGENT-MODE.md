# Agent mode: running PKD inside Claude

Agent mode runs the daily digest and the weekly update in Claude cloud sessions, started by scheduled
tasks in the Claude project. Nothing needs to run on Harris's machine: no Ollama, no API key.

| Step | Local mode | Agent mode |
|---|---|---|
| Fetch | HTTP fetchers | the session's connectors (Firecrawl: arXiv, Hacker News, YouTube, page scrape) |
| Store, dedup | pkd | pkd, from connector records through fixed field mappings |
| Filter, summarise | Ollama | the session reads each source and decides keep / drop |
| Propose | Sonnet via API | the session, in the same patch format |
| Check support | Haiku or MiniCheck | a blind subagent that sees only claim + quote pairs |
| Quote match, allowlist, apply, lint | pkd | pkd (unchanged) |
| Review | run branch | run branch opened as a pull request; Harris merges |
| State | data/ on disk | the `pkd-state` branch (SQLite store and digests) |

The session is still an untrusted proposer. A claim lands only when its quote is found in the stored
source text (fuzzy match, 0.92) and the blind checker said "supported". Sources are stored from
connector records by pkd, so the session cannot write the text that its own quotes are matched against
beyond copying connector output into the records file.

## Playbook for a session

Run everything from the repo root with `PYTHONPATH=src python -m pkd ...` (or `pkd ...` if installed).
`RUN` is the run id printed by the first step; pass it as `--run RUN` to every later step.

### Weekly update

1. `pkd agent state-pull`, `pkd agent sync-runs`, then `pkd agent plan` (prints `RUN` and `data/agent/RUN/plan.json`).
2. For every task in plan.json, make the connector call it names and write one line per record to
   `data/agent/RUN/records.jsonl`: `{"task_id": "...", "record": {...}}`, the record shaped as the task's
   `record` field says, fields copied as returned. After each task add
   `{"task_id": "...", "status": "ok"}`, or `{"task_id": "...", "status": "failed", "error": "..."}`.
   - arxiv: `alexandria_library_read` with the task's `call`; one line per entry of `papers`.
   - hn: the task's `call`; for each hit that looks on-topic, `firecrawl_scrape` its `url` (markdown) and put
     the markdown under `"article"`. Skip hits without a useful article.
   - youtube: `channel_videos`, then `video_transcript` (`text_only: true`) for videos newer than `since`;
     at most 3 videos per channel per run.
   - rss: scrape the feed, then scrape (markdown) each entry newer than `since`; at most 5 per feed.
   A task the connectors can't serve is `failed` with the reason; never invent a record.
3. `pkd agent import --run RUN`.
4. `pkd agent packet --run RUN`. Exit code 5 means 3 runs already await review: stop and report that.
5. Read `packet.json`. For each topic write decisions and patches to `data/agent/RUN/proposal.json`:
   ```json
   {"filter": [{"work_id": "w_...", "topic": "mcp-servers", "decision": "keep", "score": 0.9}],
    "patches": [{"page": "mcp-servers/transports.md", "section": "Findings", "claim": "...",
                 "evidence": "<exact words copied from the item text>", "work_id": "w_...",
                 "volatility": "low|medium|high", "supersedes": null,
                 "relations": [{"type": "uses", "target": "mcp-servers/json-rpc.md"}]}]}
   ```
   - Give a decision for every item. Keep only items that add concrete technical knowledge inside the
     topic scope; keep at most `cap` per topic.
   - One atomic claim per patch, one line, under 300 characters. Stay close to the evidence: the checker
     rejects any word the quote doesn't establish (a method name the quote doesn't mention, "because",
     "only", "doubled", a scope like "in production"). In the first live run, 13 of 18 paraphrased
     claims were rejected; near-literal restatements all passed.
   - `evidence` is copied exactly from that item's `text` (no ellipses, no edits), long enough to support
     the claim on its own.
   - `page` is `<topic>/<slug>.md` with a lowercase-hyphen slug; reuse existing pages from `pages` when
     they fit. `supersedes` names an active claim id on the same page that the new claim replaces.
   - `relations`: only links the claim itself justifies, to a page that exists or that another patch
     in this proposal creates. Usually none or one.
6. `pkd agent checks --run RUN` writes `checks_todo.json`. Start one subagent and give it only that file's
   contents and this instruction: "For each pair, answer supported only if the quote alone, read
   literally, establishes the claim; otherwise unsupported. Return JSON {id: verdict}." Save its answer
   to `data/agent/RUN/verdicts.json`. Do not check the pairs yourself.
   If pairs come back unsupported, you may rewrite those claims once (closer to the quote, or with a
   longer quote copied exactly), run `checks` again, and send only the new pairs to a fresh subagent.
   Merge both answers into `verdicts.json`. Drop a claim that fails twice.
7. `pkd agent finish --run RUN`. If it prints a branch, `git push -u origin run/RUN` and open a pull
   request from it to `main` titled "Brain update RUN", body = `digests/RUN.md`.
8. `pkd agent state-push --message "weekly RUN"` (always, also when nothing was accepted).
9. Refresh the wiki page (see "The wiki page" below).
10. Report: claims accepted per topic, the PR link, failed tasks, and anything rejected and why.

### Daily digest

1. `pkd agent state-pull`, `pkd agent sync-runs`, `pkd agent plan --daily` (Hacker News only, last 30 hours).
2. Fetch as in weekly step 2 (hn tasks only; scrape articles only for on-topic hits), then
   `pkd agent import --run RUN`.
3. `pkd agent daily-packet --run RUN`, read it, write `data/agent/RUN/daily_picks.json`:
   `[{"work_id": "w_...", "topic": "...", "why": "one line"}]`, best first, at most `max_items`.
4. `pkd agent daily-write --run RUN`, then `pkd agent state-push --message "daily RUN"`.
5. Refresh the wiki page (see "The wiki page" below).
6. Reply with the digest's contents.

Daily digests live on the `pkd-state` branch under `digests/daily/`.

## The wiki page

Harris browses the wiki as a private Claude artifact: a map of topics and pages, claims with their
quotes, a review view, daily picks and run history. `pkd site` builds it from what is already pushed
(`main`, open `run/*` branches, `pkd-state`), so run it after `state-push`:

1. `pkd site` writes `data/site/index.html` (fixed template) and `data/site/wiki.json` (all the data).
2. Publish only `data/site/wiki.json`, as `wiki.json`, to the existing artifact with `publish_files`
   (slug from the run's instructions, `base_version` from `get_artifact`, no title, no `mode`). Never
   create a second artifact. Publish `index.html` too only when the template itself changed.
3. If publishing fails, say so in the report. The run itself still counts.

Claims that exist only on a run branch show as "Not reviewed yet" until the branch is merged. After a
merge, the page catches up on the next run.

## Keeping open runs mergeable

Each run branch starts from main and carries full `wiki/claims.jsonl` and `wiki/graph.jsonl` exports, so
once one run is merged, every other open run conflicts on those two files. `pkd agent sync-runs` merges
main into each open run branch, resolves those two files as the union of both sides (deduplicated, in
export order) and pushes. Any other conflict is left alone and reported as "needs a person" (exit 1).
Every session runs it first; run it by hand after merging a run PR if another one is still open.

## Reviewing

Each weekly run with accepted claims becomes a pull request `run/<date>` into `main`. Merge it to accept,
or close it and delete the branch to reject; the next run marks the claims of a deleted branch rejected.
Only `main` is served to agents over MCP.
