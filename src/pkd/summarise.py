"""SUMMARISE: the local model condenses each kept item and pulls out key passages verbatim.
Passages that are not actually in the source are dropped, so Claude only ever quotes real text."""
from __future__ import annotations

from .local_llm import LocalLLM
from .verify import QUOTE_THRESHOLD, quote_match

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "key_passages": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
    },
    "required": ["summary", "key_passages"],
}

SUMMARY_PROMPT = """Summarise this source for a technical research wiki in 3-6 sentences.
Then copy up to 8 key passages EXACTLY as written in the source (word for word, no paraphrasing):
the sentences that carry its main findings, numbers, methods or claims.

Title: {title}
Source:
{text}"""


def summarise(item, llm: LocalLLM) -> tuple[str, list[str], int]:
    """Return (summary, verified verbatim passages, number of passages dropped as not verbatim)."""
    out = llm.generate_json(SUMMARY_PROMPT.format(title=item["title"], text=item["text"][:20000]), SUMMARY_SCHEMA)
    kept, dropped = [], 0
    for p in out.get("key_passages", []):
        p = " ".join(str(p).split())
        if p and quote_match(p, item["text"]) >= QUOTE_THRESHOLD:
            kept.append(p)
        else:
            dropped += 1
    return str(out.get("summary", "")).strip(), kept, dropped
