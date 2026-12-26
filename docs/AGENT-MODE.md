# Agent mode: running PKD inside Claude

Agent mode runs the daily digest and the weekly update in Claude cloud sessions, started by scheduled
tasks in the Claude project. Nothing needs to run on Harris's machine: no Ollama, no API key.

| Step | Local mode | Agent mode |
|---|---|---|
| Fetch | HTTP fetchers | pkd itself where the network allows, else a page-fetch connector (see "Where pages come from") |
| Store, dedup | pkd | pkd, from the saved pages through fixed field mappings |
| Filter, summarise | Ollama | the session reads each source and decides keep / drop |
| Propose | Sonnet via API | the session, in the same patch format |
| Check support | Haiku or MiniCheck | a blind subagent that sees only claim + quote pairs |
| Quote match, allowlist, apply, lint | pkd | pkd (unchanged) |
| Review | run branch | run branch opened as a pull request; Harris merges |
| State | data/ on disk | the `pkd-state` branch (SQLite store and digests) |

The session is still an untrusted proposer. A claim lands only when its quote is found in the stored
source text (fuzzy match, 0.92) and the blind checker said "supported". Sources are parsed by pkd from
the saved connector results, so the session never types the text that its own quotes are matched against.

## Where pages come from

| Source | Address | Fetched by |
|---|---|---|
| Papers | arXiv API, one query per topic | direct, else TinyFish |
| Hacker News | HN search API, every story over the points floor, filtered here | direct, else TinyFish |
| Blogs, YouTube channel listings | their RSS / Atom feeds | direct, else TinyFish |
| Articles | the page itself | direct, else TinyFish, else Parallel Search |
| Video transcripts | YouTube | Firecrawl, 5 credits each, at most `youtube_max_transcripts` (8) per run |

"Direct" needs an environment whose network allows the host (at least `export.arxiv.org`,
`hn.algolia.com`, `www.youtube.com` and the feed hosts in config/topics.yaml). pkd tries it first and
leaves everything to the connector when the network is closed, so nothing here changes if that is opened.

TinyFish `fetch_content` is free up to 1,000 pages a day (pricing page, December 2026; resets 00:00 UTC). A
weekly run over 14 topics needs 36 listing pages plus the articles it picks, a daily run about 1 plus
articles. Use only `fetch_content`: its browser, agent, dataset and research tools cost money.
Transcripts are the only step that can run out of credits; when they do, the YouTube tasks fail on their
own, their cursors stay put, and the next run asks again.

## Playbook for a session

Run everything from the repo root with `PYTHONPATH=src python -m pkd ...` (or `pkd ...` if installed).
`RUN` is the run id printed by the first step; pass it as `--run RUN` to every later step.

### Weekly update

1. `pkd agent state-pull`, `pkd agent sync-runs`, then `pkd agent plan` (prints `RUN`).
2. Gather. `pkd agent fetch --run RUN` gets what it can itself, writes `data/agent/RUN/todo.json` and
   prints `next`. Follow `next` until it says `pkd agent collect`:
   - **Pages.** Call TinyFish `fetch_content` once per entry of `batches`, with exactly those arguments.
     The results are large, so the tool saves each to a file and names it: pass those files to
     `pkd agent save --run RUN FILE...`. Don't read or retype them. (If a result does come back inline,
     write it unchanged to a file and save that.) `save` prints what failed and rewrites todo.json. For an
     article that failed there, call Parallel Search `web_fetch` with `full_content: true` and save that
     result the same way; include the last URL of the batch too, so the result is big enough to be a file.
     A page that fails three times is given up on.
   - **Picks.** Read `candidates.txt` (every new story and video, one line each; `[topic]` is only a word
     match, judge by the title). Write `data/agent/RUN/picks.json`, then `pkd agent fetch` again:
     `{"hn": {"<id>": ["mcp-servers"]}, "youtube": {"<id>": ["agent-harnesses", "coding-agents"]}}`.
     Pick stories likely to hold concrete technical knowledge for a topic. Videos cost credits: best
     first, at most 8. Nothing worth picking is `{"hn": {}, "youtube": {}}`.
   - **Transcripts.** Call Firecrawl `firecrawl_batch_create` once with the `transcripts` arguments and pass
     the file it saves to `pkd agent save`. If Firecrawl is out of credits, go on without them.
3. `pkd agent collect --run RUN` (builds records.jsonl and lists failed tasks), then `pkd agent import --run RUN`.
4. `pkd agent packet --run RUN`. Exit code 5 means 3 runs already await review: stop and report that.
5. Read `packet.json` one topic at a time (it is long). For each topic write decisions and patches to `data/agent/RUN/proposal.json`:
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
2. Gather as in weekly steps 2 and 3 (no videos), up to and including `pkd agent import --run RUN`.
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
