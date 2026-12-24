# Running PKD

This page covers local mode, on your own machine with Ollama and an API key. To run PKD in scheduled Claude cloud sessions instead, see [AGENT-MODE.md](AGENT-MODE.md).

## One-time setup

1. Python 3.11+, then `pip install -e ".[dev]"` in the repo.
2. Local models with [Ollama](https://ollama.com):
   ```bash
   ollama pull embeddinggemma        # embedding pre-filter
   ollama pull gemma4:e4b            # filter judge + summariser (pick the Q4 build)
   ```
   Model names are set under `models:` in `config/topics.yaml`; change them there if your tags differ.
3. Claude access for the propose and check steps. Use a Console API key, never your subscription:
   `ant auth login` (browser sign-in to a Claude Console account), or set `ANTHROPIC_API_KEY`.
4. Optional extras: `pip install -e ".[articles]"` (better article text from RSS pages),
   `".[whisper]"` (transcribe videos without captions; also set `run.whisper_fallback: true`),
   `".[minicheck]"` (local checker instead of Haiku; run with `--checker minicheck`).
5. Check the seed sources in `config/topics.yaml`. YouTube channel ids were looked up; the RSS feed
   list is a starting point, so drop any feed that 404s in the first run's fetch log.

## A run

```bash
pkd run                 # fetch -> filter -> summarise -> propose -> verify -> apply -> lint
pkd run --no-fetch      # reuse what is already stored
pkd run --opus          # propose with Opus for this run only
pkd run --max-budget-usd 0.5
```

Each run:
- refuses to start on battery or without Ollama (`--force` overrides) and warns when there's no GPU;
- takes `data/pkd.lock` (stale after the 2-hour limit) so runs never overlap;
- pauses when 3 run branches already await review (`run.max_open_runs`);
- stops spending at `run.max_budget_usd` and logs the real cost in `data/pkd.sqlite` (`runs` table);
- writes only to a new branch `run/<date-time>` through a temporary git worktree, so your checkout is untouched;
- deletes the branch again if nothing was accepted (quiet weeks produce nothing).

## Reviewing

```bash
git branch --list 'run/*'
git diff main...run/2026-12-21-0900          # the pages, claims.jsonl and digests/<run>.md
git merge run/2026-12-21-0900                # accept
git branch -D run/2026-12-21-0900            # reject: the next run marks its claims rejected
```

Only `main` is served to agents (`pkd serve --ref main`).

## Calibrating the filter

Label 50-100 stored items in a JSONL file, one per line: `{"work_id": "w_…", "relevant": true}`. Then:

```bash
pkd filter-calibrate labels.jsonl   # writes data/filter_threshold.json (threshold, precision, recall, F1)
```

## The daily Hacker News digest

```bash
pkd daily               # fetch HN for every topic, rank the last 30 hours, write the digest
```

It writes `data/digests/daily/<date>.md` (top 15 across topics, `daily:` in the config) and changes
nothing in the wiki: the weekly run still judges every item itself. If Ollama isn't running it ranks
by HN points instead and says so at the top.

## Scheduling (daily digest + weekly run, catching up missed runs)

```bash
pkd schedule                                   # files for this OS into scheduler/ (git-ignored)
pkd schedule --os windows --daily-at 07:30 --weekly-on sun --weekly-at 09:00
```

This writes two jobs and installs nothing. Each file's first line is the command that installs it:

- **Windows**: `pkd-daily.xml`, `pkd-weekly.xml` for Task Scheduler
  (`schtasks /Create /TN "pkd-daily" /XML "scheduler\pkd-daily.xml"`). Missed runs start as soon as
  possible; jobs don't start on battery.
- **macOS**: two LaunchAgents (`com.pkd.daily.plist`, `com.pkd.weekly.plist`); launchd runs missed
  calendar jobs on wake. Logs go to `data/logs/`.
- **Linux**: systemd user units and timers with `Persistent=true`.

The jobs run with the Python that ran `pkd schedule`, so run it from the environment pkd is installed
in. They need Claude access without a terminal: `ant auth login` once as the same user works, or set
`ANTHROPIC_API_KEY` as a user environment variable (on Linux, add `Environment=ANTHROPIC_API_KEY=...`
to the weekly service).

`pkd run` exits non-zero on failure (1 = run failed, 3 = locked, 4 = preflight), so the scheduler shows it.
