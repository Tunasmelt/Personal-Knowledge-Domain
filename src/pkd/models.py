"""Core records passed between pipeline stages."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Item:
    """One fetched source document (paper, HN story, transcript)."""
    source: str            # "arxiv" | "hn" | ...
    source_id: str         # e.g. arXiv id without version, HN object id
    url: str
    title: str
    text: str              # abstract / story text / transcript
    topic: str
    version: str = ""      # e.g. arXiv "v2"
    published: str = ""    # ISO date
    licence: str = ""
    points: int | None = None
    work_id: str = ""      # assigned by the store


@dataclass
class Claim:
    """A claim proposed by the model, with an evidence quote from the raw text."""
    claim: str
    evidence: str
    work_id: str
    page: str              # relative to wiki/pages, e.g. "mcp-servers/transports.md"
    section: str = "Notes"
    volatility: str = "medium"   # low | medium | high -> sets stale_after
    supersedes: str | None = None
    relations: list[tuple[str, str]] = field(default_factory=list)   # (type, target page)
    claim_id: str = ""


@dataclass
class VerifyResult:
    claim: Claim
    quote_ok: bool
    quote_score: float
    support: str           # "supported" | "unsupported" | "unchecked"
    reasons: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.quote_ok and self.support == "supported"
