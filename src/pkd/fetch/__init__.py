"""Source fetchers. Each one searches its site the way that site works and returns Items."""
from __future__ import annotations

import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

Getter = Callable[[str], bytes]

USER_AGENT = "pkd/0.1 (personal knowledge wiki)"


def http_get(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https hosts
        return resp.read()


def window_start(cursor: str | None, overlap_days: int, default_days: int = 30) -> datetime:
    """Start of the fetch window: the last cursor minus the overlap, or default_days back on first run."""
    now = datetime.now(timezone.utc)
    if cursor:
        return datetime.fromisoformat(cursor) - timedelta(days=overlap_days)
    return now - timedelta(days=default_days)
