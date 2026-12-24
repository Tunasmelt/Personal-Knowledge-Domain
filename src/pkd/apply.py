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
RELATED = "Related"
_CLAIM_LINE = re.compile(r"\^(?P<id>c_[0-9a-f]{12})\s*$")


def claim_id_for(claim: str, work_id: str, page: str) -> str:
    return "c_" + hashlib.sha256(f"{page}\0{work_id}\0{claim}".encode()).hexdigest()[:12]


def safe_page_path(wiki_pages: Path, page: str) -> Path:
    root = wiki_pages.resolve()
    target = (root / page).resolve()
    if root not in target.parents:
        raise ValueError(f"refusing to write outside {root}: {page}")
    return target


def _frontmatter(title: str, topic: str, updated: str, n_active: int, relations: list[tuple[str, str]]) -> str:
    rel = "".join(f"  - {{type: {t}, target: {d}}}\n" for t, d in relations)
    return (
        "---\n"
        f"okf_version: \"{OKF_VERSION}\"\n"
        f"title: \"{title}\"\n"
        f"topic: {topic}\n"
        f"updated: {updated}\n"
        f"active_claims: {n_active}\n"
        "generated: true\n"
        + (f"x-relations:\n{rel}" if relations else "")
        + "---\n"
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


def _render(title: str, topic: str, sections: dict[str, list[str]], relations: list[tuple[str, str]] = ()) -> str:
    n_active = sum(1 for lines in sections.values() for l in lines if l.startswith("- ") and "~~" not in l)
    today = datetime.now(timezone.utc).date().isoformat()
    out = [_frontmatter(title, topic, today, n_active, list(relations)), f"# {title}\n"]
    for name, lines in sections.items():
        if name == RELATED:
            continue
        out.append(f"## {name}\n")
        out.extend(lines)
        out.append("")
    if relations:
        out.append(f"## {RELATED}\n")
        out.extend(f"* {t.replace('_', ' ')}: [[{d.removesuffix('.md')}]]" for t, d in relations)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def apply_results(results: list[VerifyResult], store: Store, wiki_pages: Path, run_id: str | None = None) -> list[str]:
    """Write every accepted claim. Returns the list of pages touched."""
    touched: dict[Path, tuple[str, str, dict[str, list[str]]]] = {}
    new_ids: set[str] = set()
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
        new_ids.add(cid)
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
    # Relations are written after all claims, and only to pages that exist, so a link never dangles.
    root = wiki_pages.resolve()
    touched_pages = {str(p.resolve().relative_to(root)) for p in touched}
    exists = lambda page: page in touched_pages or (root / page).exists()
    for r in results:
        if r.accepted and r.claim.claim_id in new_ids:
            for rtype, target in r.claim.relations:
                if exists(target):
                    store.add_relation(r.claim.page, rtype, target, r.claim.claim_id)
    for path, (title, topic, sections) in touched.items():
        page = str(path.resolve().relative_to(root))
        rels = [(row["type"], row["dst_page"]) for row in store.page_relations(page) if exists(row["dst_page"])]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_render(title, topic, sections, rels))
    return sorted(str(p.relative_to(wiki_pages.resolve())) for p in touched)
