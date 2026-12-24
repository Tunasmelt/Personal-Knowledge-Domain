"""DAILY: a Hacker News digest. Fetches HN only, ranks what arrived in the last day per topic with the
local filter, and writes a short Markdown digest for Harris to skim. Nothing is written to the wiki and
no filter decision is recorded, so the weekly run still sees (and judges) every item itself."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config
from .fetch import Getter, http_get
from .filter import filter_items
from .ingest import ingest
from .store import Store


@dataclass
class DailyReport:
    path: Path | None = None
    picked: list[dict] = field(default_factory=list)
    failed_queries: int = 0
    ranked_by: str = "local judge"


def recent_hn(store: Store, topic: str, since_iso: str) -> list:
    return store.db.execute(
        "SELECT i.* FROM items i JOIN item_topics t ON t.work_id=i.work_id AND t.topic=? "
        "WHERE i.source='hn' AND i.first_seen >= ? ORDER BY i.points DESC",
        (topic, since_iso),
    ).fetchall()


def run_daily(cfg: Config, store: Store, out_dir: Path, llm=None, get: Getter = http_get,
              fetch: bool = True, now: datetime | None = None) -> DailyReport:
    now = now or datetime.now(timezone.utc)
    report = DailyReport()
    if fetch:
        report.failed_queries = ingest(cfg, store, get=get, sources=("hn",)).failed_queries
    since = (now - timedelta(hours=cfg.daily.hn_lookback_hours)).isoformat(timespec="seconds")
    seen: set[str] = set()
    for topic in cfg.topics.values():
        rows = [r for r in recent_hn(store, topic.slug, since) if r["work_id"] not in seen]
        if not rows:
            continue
        by_id = {r["work_id"]: r for r in rows}
        scored: list[tuple[float, object]] = []
        if llm is not None:
            try:
                fr = filter_items(rows, topic, cfg.filter, llm)
                scored = [(s.score, by_id[s.work_id]) for s in fr.keep + fr.overflow]
            except OSError:
                llm = None   # local model server is down: fall back to points for the rest of the digest
        if llm is None:
            report.ranked_by = "Hacker News points (local model unavailable)"
            scored = [(None, r) for r in rows]
        for score, r in scored:
            seen.add(r["work_id"])
            report.picked.append({"topic": topic.slug, "topic_title": topic.title, "title": r["title"],
                                  "url": r["url"], "points": r["points"], "score": score})
    report.picked.sort(key=lambda p: (-(p["score"] or 0), -(p["points"] or 0)))
    report.picked = report.picked[: cfg.daily.max_items]
    out_dir.mkdir(parents=True, exist_ok=True)
    report.path = out_dir / f"{now.date().isoformat()}.md"
    report.path.write_text(render(report, now))
    return report


def render(report: DailyReport, now: datetime) -> str:
    lines = [f"# Hacker News digest, {now.date().isoformat()}", "",
             f"Ranked by {report.ranked_by}. {len(report.picked)} items."]
    if report.failed_queries:
        lines.append(f"{report.failed_queries} HN queries failed; see `pkd` logs.")
    lines.append("")
    if not report.picked:
        lines.append("Nothing relevant today.")
    by_topic: dict[str, list[dict]] = {}
    for p in report.picked:
        by_topic.setdefault(p["topic_title"], []).append(p)
    for title, items in by_topic.items():
        lines += [f"## {title}", ""]
        for p in items:
            extra = f", relevance {p['score']:.2f}" if p["score"] is not None else ""
            why = f": {p['why']}" if p.get("why") else ""
            lines.append(f"- [{p['title']}]({p['url']}) ({p['points'] or 0} points{extra}){why}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
