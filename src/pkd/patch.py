"""Parse and validate model-proposed JSON patches. The model is an untrusted proposer:
everything it returns is checked here by deterministic code before anything is written."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .models import Claim

PAGE_RE = re.compile(r"^(?P<topic>[a-z0-9][a-z0-9-]{0,63})/(?P<slug>[a-z0-9][a-z0-9-]{0,79})\.md$")
SECTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ,()'/-]{0,79}$")
CLAIM_ID_RE = re.compile(r"^c_[0-9a-f]{12}$")
ALLOWED_KEYS = {"page", "section", "claim", "evidence", "work_id", "volatility", "supersedes", "relations"}
RELATION_TYPES = {"uses", "part_of", "extends", "contradicts", "alternative_to", "related_to"}
MAX_RELATIONS = 5
REQUIRED_KEYS = {"page", "claim", "evidence", "work_id"}
VOLATILITY = {"low", "medium", "high"}
MAX_CLAIM = 600
MAX_EVIDENCE = 1500


class PatchError(ValueError):
    pass


@dataclass
class ParsedPatch:
    claims: list[Claim] = field(default_factory=list)
    rejected: list[tuple[int, str]] = field(default_factory=list)   # (index, reason)


def _check_one(p: object, topics: set[str]) -> Claim:
    if not isinstance(p, dict):
        raise PatchError("patch entry is not an object")
    extra = set(p) - ALLOWED_KEYS
    if extra:
        raise PatchError(f"unknown keys: {sorted(extra)}")
    missing = REQUIRED_KEYS - set(p)
    if missing:
        raise PatchError(f"missing keys: {sorted(missing)}")
    for k, v in p.items():
        if k != "relations" and v is not None and not isinstance(v, str):
            raise PatchError(f"{k} must be a string")
    m = PAGE_RE.match(p["page"])
    if not m:
        raise PatchError(f"page path not allowed: {p['page']!r}")
    if m.group("topic") not in topics:
        raise PatchError(f"unknown topic: {m.group('topic')}")
    section = p.get("section") or "Notes"
    if not SECTION_RE.match(section):
        raise PatchError(f"section name not allowed: {section!r}")
    claim, evidence = p["claim"].strip(), p["evidence"].strip()
    if not claim or len(claim) > MAX_CLAIM or "\n" in claim:
        raise PatchError("claim must be one non-empty line under 600 chars")
    if not evidence or len(evidence) > MAX_EVIDENCE:
        raise PatchError("evidence must be non-empty and under 1500 chars")
    vol = p.get("volatility") or "medium"
    if vol not in VOLATILITY:
        raise PatchError(f"volatility must be one of {sorted(VOLATILITY)}")
    sup = p.get("supersedes")
    if sup is not None and not CLAIM_ID_RE.match(sup):
        raise PatchError("supersedes must be a claim id like c_0123456789ab")
    relations = []
    rels = p.get("relations") or []
    if not isinstance(rels, list) or len(rels) > MAX_RELATIONS:
        raise PatchError(f"relations must be a list of at most {MAX_RELATIONS}")
    for r in rels:
        if not isinstance(r, dict) or set(r) != {"type", "target"}:
            raise PatchError('each relation must be {"type": ..., "target": ...}')
        if r["type"] not in RELATION_TYPES:
            raise PatchError(f"relation type must be one of {sorted(RELATION_TYPES)}")
        tm = PAGE_RE.match(r["target"]) if isinstance(r["target"], str) else None
        if not tm or tm.group("topic") not in topics:
            raise PatchError(f"relation target not allowed: {r['target']!r}")
        if r["target"] == p["page"]:
            raise PatchError("a page cannot relate to itself")
        relations.append((r["type"], r["target"]))
    return Claim(claim=claim, evidence=evidence, work_id=p["work_id"], page=p["page"],
                 section=section, volatility=vol, supersedes=sup, relations=relations)


def parse_patch(text: str, topics: set[str]) -> ParsedPatch:
    """Parse {"patches": [...]}; invalid entries are rejected individually with a reason."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PatchError(f"not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"patches"} or not isinstance(data["patches"], list):
        raise PatchError('top level must be exactly {"patches": [...]}')
    out = ParsedPatch()
    for i, p in enumerate(data["patches"]):
        try:
            out.claims.append(_check_one(p, topics))
        except PatchError as exc:
            out.rejected.append((i, str(exc)))
    return out
