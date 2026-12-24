# Running PKD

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
4. Optional local checker instead of Haiku: `pip install minicheck` and run with `--checker minicheck`.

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

## Scheduling (weekly, at logon, catching up missed runs)

- **Windows**: Task Scheduler, trigger "At log on" plus weekly; tick "Run task as soon as possible after a scheduled start is missed" and "Start only if on AC power". Action: `pkd --root C:\path\to\repo run`.
- **macOS**: a LaunchAgent with `StartCalendarInterval` (weekly) and `RunAtLoad`; launchd runs missed calendar jobs on wake.
- **Linux**: a systemd user timer with `OnCalendar=weekly` and `Persistent=true` (catches up missed runs).

`pkd run` exits non-zero on failure (1 = run failed, 3 = locked, 4 = preflight), so the scheduler shows it.
