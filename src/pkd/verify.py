"""VERIFY: (1) the evidence quote must appear in the raw source text (fuzzy span match);
(2) a separate model must judge that the quote supports the claim. Claude never grades itself."""
from __future__ import annotations

from difflib import SequenceMatcher
from typing import Protocol

from .dedup import normalise_text
from .models import Claim, VerifyResult
from .store import Store

QUOTE_THRESHOLD = 0.92


def quote_match(evidence: str, raw: str) -> float:
    """Best similarity (0-1) between the evidence and any same-length word window of the raw text."""
    ev, rw = normalise_text(evidence), normalise_text(raw)
    if not ev:
        return 0.0
    if ev in rw:
        return 1.0
    ev_words, rw_words = ev.split(), rw.split()
    n = len(ev_words)
    if n == 0 or len(rw_words) == 0:
        return 0.0
    best = 0.0
    sm = SequenceMatcher(autojunk=False)
    sm.set_seq2(ev)
    for width in {n - 1, n, n + 1} - {0}:
        for i in range(0, max(1, len(rw_words) - width + 1)):
            sm.set_seq1(" ".join(rw_words[i : i + width]))
            if sm.real_quick_ratio() <= best or sm.quick_ratio() <= best:
                continue
            best = max(best, sm.ratio())
            if best == 1.0:
                return best
    return best


class SupportChecker(Protocol):
    """Judges whether `evidence` entails `claim`. Must not be the model that proposed the claim."""
    def check(self, claim: str, evidence: str) -> str: ...   # "supported" | "unsupported" | "unchecked"


class NoChecker:
    """Default: nothing is auto-accepted until a real checker (MiniCheck / Haiku) is configured."""
    def check(self, claim: str, evidence: str) -> str:
        return "unchecked"


def verify_claims(claims: list[Claim], store: Store, checker: SupportChecker | None = None) -> list[VerifyResult]:
    checker = checker or NoChecker()
    results = []
    for c in claims:
        reasons: list[str] = []
        item = store.get_item(c.work_id)
        if item is None:
            results.append(VerifyResult(c, False, 0.0, "unchecked", ["unknown work_id"]))
            continue
        page_topic = c.page.split("/", 1)[0]
        if item["topic"] != page_topic:
            reasons.append(f"source topic {item['topic']} does not match page topic {page_topic}")
        score = quote_match(c.evidence, item["text"])
        quote_ok = score >= QUOTE_THRESHOLD and not reasons
        if score < QUOTE_THRESHOLD:
            reasons.append(f"evidence not found in source (best match {score:.2f})")
        if c.supersedes:
            old = store.get_claim(c.supersedes)
            if old is None or old["status"] != "active" or old["page"] != c.page:
                quote_ok = False
                reasons.append("supersedes must name an active claim on the same page")
        support = checker.check(c.claim, c.evidence) if quote_ok else "unchecked"
        if quote_ok and support != "supported":
            reasons.append(f"support check: {support}")
        results.append(VerifyResult(c, quote_ok, score, support, reasons))
    return results


def coverage(results: list[VerifyResult], work_ids: list[str]) -> dict[str, str]:
    """Mark each source as fully / partly / not covered by accepted claims."""
    out = {}
    for w in work_ids:
        mine = [r for r in results if r.claim.work_id == w]
        acc = [r for r in mine if r.accepted]
        out[w] = "not" if not acc else ("full" if len(acc) == len(mine) else "partly")
    return out
