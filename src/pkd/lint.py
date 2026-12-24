"""LINT: structural checks on every page."""
from __future__ import annotations

import re
from pathlib import Path

REQUIRED_FM = ("okf_version", "title", "topic", "updated")
_ID = re.compile(r"\^(c_[0-9a-f]{12})\s*$")


def lint_page(path: Path, topic_dir: str) -> list[str]:
    problems = []
    text = path.read_text()
    if not text.startswith("---\n") or text.count("---\n") < 2:
        return [f"{path}: missing frontmatter"]
    fm = text.split("---\n", 2)[1]
    for key in REQUIRED_FM:
        if not re.search(rf"^{key}:", fm, re.M):
            problems.append(f"{path}: frontmatter missing {key}")
    m = re.search(r"^topic:\s*(\S+)", fm, re.M)
    if m and m.group(1) != topic_dir:
        problems.append(f"{path}: topic {m.group(1)} does not match folder {topic_dir}")
    for target in re.findall(r"target:\s*([a-z0-9-]+/[a-z0-9-]+\.md)", fm):
        if not (path.parent.parent / target).exists():
            problems.append(f"{path}: relation target {target} does not exist")
    seen = set()
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("- "):
            idm = _ID.search(line)
            if not idm:
                problems.append(f"{path}:{n}: claim without block id")
                continue
            if idm.group(1) in seen:
                problems.append(f"{path}:{n}: duplicate claim id {idm.group(1)}")
            seen.add(idm.group(1))
            if "~~" not in line and "](http" not in line:
                problems.append(f"{path}:{n}: active claim without a source link")
    return problems


def lint_all(wiki_pages: Path) -> list[str]:
    problems = []
    for p in sorted(wiki_pages.glob("*/*.md")):
        problems += lint_page(p, p.parent.name)
    return problems
