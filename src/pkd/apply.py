"""APPLY: deterministic code writes accepted claims into wiki/pages/** only. The model never touches files."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import VerifyResult
from .store import Store

OKF_VERSION = "0.1"
STALE_DAYS = {"low": 365, "medium": 120, "high": 30}
_CLAIM_LINE = re.compile(r"\^(?P<id>c_[0-9a-f]{12})\s*$")


def claim_id_for(claim: str, work_id: str, page: str) -> str:
    return "c_" + hashlib.sha256(f"{page}\0{work_id}\0{claim}".encode()).hexdigest()[:12]


def safe_page_path(wiki_pages: Path, page: str) -> Path:
    root = wiki_pages.resolve()
    target = (root / page).resolve()
    if root not in target.parents:
        raise ValueError(f"refusing to write outside {root}: {page}")
    return target


def _frontmatter(title: str, topic: str, updated: str, n_active: int) -> str:
    return (
        "---\n"
        f"okf_version: \"{OKF_VERSION}\"\n"
        f"title: \"{title}\"\n"
        f"topic: {topic}\n"
        f"updated: {updated}\n"
        f"active_claims: {n_active}\n"
        "generated: true\n"
        "---\n"
    )


def _parse_page(text: str) -> tuple[str, dict[str, list[str]]]:
    """Return (title, {section: [lines]}) from an existing generated page."""
    body = text.split("---\n", 2)[2] if text.startswith("---\n") else text
    title, sections, current = "", {}, None
    for line in body.splitlines():
        if line.startswith("# ") and not title:
            title = line[2:].strip()
        elif line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif current and line.strip():
            sections[current].append(line)
    return title, sections


def _render(title: str, topic: str, sections: dict[str, list[str]]) -> str:
    n_active = sum(1 for lines in sections.values() for l in lines if l.startswith("- ") and "~~" not in l)
    today = datetime.now(timezone.utc).date().isoformat()
    out = [_frontmatter(title, topic, today, n_active), f"# {title}\n"]
    for name, lines in sections.items():
        out.append(f"## {name}\n")
        out.extend(lines)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def apply_results(results: list[VerifyResult], store: Store, wiki_pages: Path, run_id: str | None = None) -> list[str]:
    """Write every accepted claim. Returns the list of pages touched."""
    touched: dict[Path, tuple[str, str, dict[str, list[str]]]] = {}
    for r in results:
        if not r.accepted:
            continue
        c = r.claim
        path = safe_page_path(wiki_pages, c.page)
        topic, slug = c.page.split("/", 1)
        if path not in touched:
            if path.exists():
                title, sections = _parse_page(path.read_text())
            else:
                title, sections = slug.removesuffix(".md").replace("-", " ").capitalize(), {}
            touched[path] = (title or slug, topic, sections)
        title, topic, sections = touched[path]
        cid = claim_id_for(c.claim, c.work_id, c.page)
        c.claim_id = cid
        prev = store.get_claim(cid)
        if prev is not None and prev["status"] != "rejected":
            continue   # already applied in an earlier run
        if prev is not None:   # proposed again after Harris rejected that run: start fresh
            store.db.execute("DELETE FROM claims WHERE claim_id=?", (cid,))
        item = store.get_item(c.work_id)
        stale = (datetime.now(timezone.utc) + timedelta(days=STALE_DAYS[c.volatility])).date().isoformat()
        store.add_claim(cid, c.page, c.claim, c.evidence, c.work_id, c.volatility, stale, run_id)
        line = f"- {c.claim} ([source]({item['url']} \"{item['title'].replace(chr(34), '')}\")) ^{cid}"
        sections.setdefault(c.section, []).append(line)
        if c.supersedes:
            store.supersede(c.supersedes, cid)
            for lines in sections.values():
                for i, l in enumerate(lines):
                    m = _CLAIM_LINE.search(l)
                    if m and m.group("id") == c.supersedes and "~~" not in l:
                        text = l[2:m.start()].rstrip()
                        lines[i] = f"- ~~{text}~~ (superseded by [[#^{cid}]]) ^{c.supersedes}"
    for path, (title, topic, sections) in touched.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_render(title, topic, sections))
    return sorted(str(p.relative_to(wiki_pages.resolve())) for p in touched)
