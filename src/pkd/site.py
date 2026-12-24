"""SITE: the data file behind the browsable wiki page.

`pkd site` writes index.html (a fixed template) and wiki.json (everything the page shows). The JSON is
built only from pushed refs: the reviewed base branch, open run/* branches and the state branch. Claims
that exist only on a run branch are marked "pending", so unreviewed text is never shown as accepted.
Source texts stay in the store; only titles, links and the short quotes behind claims are published."""
from __future__ import annotations

import json
import math
import re
import shutil
import sqlite3
import subprocess
import tempfile
from collections import Counter
from importlib.resources import files
from pathlib import Path

from .agent import STATE_BRANCH, open_runs_remote
from .config import Config
from .library import frontmatter, tokens
from .run import git
from .store import now_iso

PAGES = "wiki/pages/"
_CLAIM_ID = re.compile(r"\^(c_[0-9a-f]{12})\s*$")
_PICK = re.compile(r"^- \[(?P<title>.*)\]\((?P<url>\S+)\) \((?P<points>\d+) points[^)]*\)(?:: (?P<why>.*))?$")
_ACRONYMS = {"mcp": "MCP", "llm": "LLM", "llms": "LLMs", "ai": "AI", "rag": "RAG", "api": "API", "kv": "KV",
             "tts": "TTS", "asr": "ASR", "os": "OS", "hn": "HN"}


def _show(root: Path, ref: str, path: str) -> str:
    return git(root, "show", f"{ref}:{path}", check=False)


def _jsonl(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def display_title(title: str) -> str:
    return " ".join(_ACRONYMS.get(w.lower(), w) for w in title.split())


def _plain(text: str) -> str:
    """Undo TeX escapes that arXiv abstracts carry (9.8\\% -> 9.8%). Display only."""
    return re.sub(r"\\([%$&#_])", r"\1", text)


def _sections(text: str) -> list[tuple[str, list[str]]]:
    """[(section name, claim ids in order)] of one generated page."""
    out: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            out.append((line[3:].strip(), []))
        elif out and (m := _CLAIM_ID.search(line)):
            out[-1][1].append(m.group(1))
    return [s for s in out if s[1]]


def parse_digest(text: str) -> list[dict]:
    """Picks of a daily digest, as written by daily.render."""
    items, topic = [], ""
    for line in text.splitlines():
        if line.startswith("## "):
            topic = line[3:].strip()
        elif m := _PICK.match(line):
            items.append({"topic": topic, "title": m["title"], "url": m["url"],
                          "points": int(m["points"]), "why": m["why"] or ""})
    return items


def similar_pages(texts: dict[str, str], top: int = 3, floor: float = 0.05) -> dict[str, list[str]]:
    """Nearest pages by TF-IDF cosine over titles and claims. A reading aid, not a sourced link."""
    tf = {p: Counter(tokens(t)) for p, t in texts.items()}
    df = Counter(w for c in tf.values() for w in c)
    n = len(tf)
    vec = {p: {w: k * math.log(n / df[w]) for w, k in c.items() if df[w] < n} for p, c in tf.items()}
    norm = {p: math.sqrt(sum(v * v for v in d.values())) for p, d in vec.items()}
    out = {}
    for a in vec:
        scored = []
        for b in vec:
            if a != b and norm[a] and norm[b]:
                s = sum(v * vec[b].get(w, 0) for w, v in vec[a].items()) / (norm[a] * norm[b])
                if s >= floor:
                    scored.append((-s, b))
        out[a] = [b for _, b in sorted(scored)[:top]]
    return out


def _state(root: Path, ref: str) -> dict:
    """Sources, runs and fetch health from the store on the state branch, plus the daily digests."""
    out: dict = {"items": {}, "runs": [], "fetches": [], "digests": []}
    names = git(root, "ls-tree", "-r", "--name-only", ref, check=False).splitlines()
    if "pkd.sqlite" in names:
        blob = subprocess.run(["git", "-C", str(root), "show", f"{ref}:pkd.sqlite"], capture_output=True, check=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pkd.sqlite"
            path.write_bytes(blob.stdout)
            db = sqlite3.connect(path)
            db.row_factory = sqlite3.Row
            for r in db.execute("SELECT work_id, source, url, title, published, points FROM items"):
                out["items"][r["work_id"]] = {k: r[k] for k in r.keys() if k != "work_id"}
            for r in db.execute("SELECT * FROM runs ORDER BY started DESC"):
                st = json.loads(r["stats"] or "{}")
                out["runs"].append({
                    "id": r["run_id"], "finished": r["finished"], "status": r["status"],
                    "proposed": st.get("proposed", 0), "accepted": st.get("accepted", 0),
                    "rejected": [{"claim": x.get("claim", ""), "why": "; ".join(x.get("why", []))}
                                 for x in st.get("rejected_verify", []) if isinstance(x, dict)]})
            out["fetches"] = [dict(r) for r in db.execute(
                "SELECT source, topic, COUNT(*) AS queries, SUM(ok) AS ok, SUM(n_items) AS items, "
                "MAX(started) AS last FROM fetch_attempts GROUP BY source, topic ORDER BY source, topic")]
            db.close()
    for name in sorted((n for n in names if re.fullmatch(r"digests/daily/\d{4}-\d\d-\d\d\.md", n)), reverse=True):
        out["digests"].append({"date": Path(name).stem, "items": parse_digest(_show(root, ref, name))})
    return out


def _repo_url(root: Path, remote: str) -> str:
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$",
                  git(root, "remote", "get-url", remote, check=False).strip())
    return f"https://github.com/{m.group(1)}" if m else ""


def site_data(cfg: Config, root: Path, base: str = "origin/main", remote: str = "origin") -> dict:
    subprocess.run(["git", "-C", str(root), "fetch", "-q", remote], capture_output=True)
    runs = sorted(open_runs_remote(root, base, remote))
    state = _state(root, f"{remote}/{STATE_BRANCH}")

    claims: dict[str, dict] = {}
    pages: dict[str, dict] = {}
    links: dict[tuple, dict] = {}
    for ref, run in [(base, None)] + [(f"{remote}/{b}", b.removeprefix("run/")) for b in runs]:
        for c in _jsonl(_show(root, ref, "wiki/claims.jsonl")):
            cid = c["claim_id"]
            if cid not in claims:
                claims[cid] = {"id": cid, "page": c["page"], "text": _plain(c["claim"]), "quote": _plain(c["evidence"]),
                               "source": c["work_id"], "status": c["status"], "by": c["superseded_by"],
                               "review": "pending" if run else "accepted", "run": c["run_id"],
                               "created": c["created"], "stale": c["stale_after"]}
            elif c["status"] == "deprecated" and claims[cid]["status"] == "active":
                claims[cid]["replacement"] = c["superseded_by"]   # proposed, not accepted yet
        for path in git(root, "ls-tree", "-r", "--name-only", ref, "--", PAGES).splitlines():
            if not path.endswith(".md"):
                continue
            pid, text = path.removeprefix(PAGES), _show(root, ref, path)
            fm = frontmatter(text)
            page = pages.setdefault(pid, {"id": pid, "topic": pid.split("/")[0], "sections": [],
                                          "title": display_title(str(fm.get("title") or Path(pid).stem))})
            placed = {cid for s in page["sections"] for cid in s["claims"]}
            for name, ids in _sections(text):
                sec = next((s for s in page["sections"] if s["name"] == name), None)
                if sec is None:
                    sec = {"name": name, "claims": []}
                    page["sections"].append(sec)
                sec["claims"] += [i for i in ids if i in claims and i not in placed]
        for e in _jsonl(_show(root, ref, "wiki/graph.jsonl")):
            links.setdefault((e["src"], e["type"], e["dst"]), e)

    used = {c["source"] for c in claims.values()}
    live = {p: " ".join([pg["title"]] * 2 + [claims[i]["text"] for s in pg["sections"] for i in s["claims"]])
            for p, pg in pages.items()}
    near = similar_pages(live)
    for pid, page in pages.items():
        page["similar"] = near[pid]
    pending = Counter(c["run"] for c in claims.values() if c["review"] == "pending")
    for r in state["runs"]:
        r["pending"] = pending.get(r["id"], 0)
    return {
        "generated": now_iso(), "repo": _repo_url(root, remote),
        "topics": [{"id": t.slug, "title": t.title, "about": t.description} for t in cfg.topics.values()],
        "pages": sorted(pages.values(), key=lambda p: p["id"]),
        "claims": list(claims.values()),
        "links": [e for e in links.values() if e["src"] in pages and e["dst"] in pages],
        "sources": [{"id": w, **i} for w, i in state["items"].items() if w in used],
        "read": len(state["items"]),
        "runs": state["runs"], "fetches": state["fetches"], "digests": state["digests"][:60],
    }


def dump(data: dict) -> str:
    """JSON with one record per line, so diffs and partial reads stay useful."""
    parts = []
    for k, v in data.items():
        if isinstance(v, list) and v:
            rows = ",\n".join(json.dumps(x, ensure_ascii=False) for x in v)
            parts.append(f"{json.dumps(k)}: [\n{rows}\n]")
        else:
            parts.append(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def write_site(cfg: Config, root: Path, out: Path, base: str = "origin/main") -> dict:
    data = site_data(cfg, root, base)
    out.mkdir(parents=True, exist_ok=True)
    with (files("pkd") / "web" / "index.html").open("rb") as src, (out / "index.html").open("wb") as dst:
        shutil.copyfileobj(src, dst)
    (out / "wiki.json").write_text(dump(data), encoding="utf-8")
    return {"out": str(out), "pages": len(data["pages"]), "claims": len(data["claims"]),
            "pending": sum(c["review"] == "pending" for c in data["claims"]),
            "sources": len(data["sources"]), "digests": len(data["digests"])}
