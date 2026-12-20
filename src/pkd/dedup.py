"""Layered duplicate detection: source id+version, canonical URL, normalised hash, near-duplicate."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING = re.compile(r"^(utm_|ref$|ref_|fbclid$|gclid$|mc_|s$)")


def canonical_url(url: str) -> str:
    """Lower-case host, drop scheme differences, www, fragments, trailing slash and tracking params."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    # arXiv: /abs/2401.00001v2 and /pdf/2401.00001v2.pdf are the same work
    m = re.match(r"^/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?$", path)
    if host.endswith("arxiv.org") and m:
        host, path = "arxiv.org", f"/abs/{m.group(1)}"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)))
    return urlunsplit(("https", host, path, query, ""))


def normalise_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(normalise_text(text).encode()).hexdigest()


def shingles(text: str, k: int = 5) -> set[str]:
    words = normalise_text(text).split()
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def is_near_duplicate(a: str, b: str, threshold: float = 0.8) -> bool:
    return jaccard(shingles(a), shingles(b)) >= threshold
