"""FILTER: embedding pre-filter, then a local yes/no relevance judge at temperature 0.
A calibrated threshold plus a per-topic cap; anything over the cap goes to the overflow list.
Empty weeks are fine: nothing is forced through."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import FilterCfg, Topic
from .local_llm import LocalLLM, cosine

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "string", "enum": ["yes", "no"]},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
    },
    "required": ["relevant", "confidence"],
}

JUDGE_PROMPT = """You decide whether a source is worth adding to a personal research wiki.

Topic: {title}
Topic scope: {description}

Source title: {item_title}
Source text:
{item_text}

Answer "yes" only if the source adds concrete, new technical knowledge inside the topic scope
(methods, measurements, failure modes, designs, benchmarks). Announcements, opinion pieces without
substance, and items only loosely related are "no". Give your confidence from 0 to 100."""


@dataclass
class Scored:
    work_id: str
    prescore: float
    score: float | None = None


@dataclass
class FilterResult:
    keep: list[Scored] = field(default_factory=list)
    overflow: list[Scored] = field(default_factory=list)
    drop: list[Scored] = field(default_factory=list)


def judge_score(answer: dict) -> float:
    """Map the judge's yes/no + confidence to P(relevant) in [0, 1]."""
    conf = max(0, min(100, int(answer.get("confidence", 0)))) / 100
    return conf if answer.get("relevant") == "yes" else 1 - conf


def filter_items(items: list, topic: Topic, cfg: FilterCfg, llm: LocalLLM, threshold: float | None = None) -> FilterResult:
    threshold = cfg.threshold if threshold is None else threshold
    res = FilterResult()
    if not items:
        return res
    vecs = llm.embed([f"{topic.title}. {topic.description}"] + [f"{i['title']}. {i['text']}" for i in items])
    topic_vec, item_vecs = vecs[0], vecs[1:]
    candidates = []
    for item, vec in zip(items, item_vecs):
        s = Scored(item["work_id"], cosine(topic_vec, vec))
        if s.prescore >= cfg.prefilter_min:
            candidates.append((item, s))
        else:
            res.drop.append(s)
    passed = []
    for item, s in candidates:
        answer = llm.generate_json(
            JUDGE_PROMPT.format(title=topic.title, description=topic.description,
                                item_title=item["title"], item_text=item["text"][:6000]),
            JUDGE_SCHEMA,
        )
        s.score = judge_score(answer)
        (passed if s.score >= threshold else res.drop).append(s)
    passed.sort(key=lambda s: (-s.score, -s.prescore))
    res.keep, res.overflow = passed[: cfg.cap_per_topic], passed[cfg.cap_per_topic :]
    return res


def calibrate(scored_labels: list[tuple[float, bool]]) -> dict:
    """Pick the judge threshold that maximises F1 on items Harris has labelled.
    scored_labels: (judge score, labelled relevant?)."""
    best = {"threshold": 0.5, "f1": 0.0, "precision": 0.0, "recall": 0.0, "n": len(scored_labels)}
    for t in sorted({round(s, 2) for s, _ in scored_labels}):
        tp = sum(1 for s, y in scored_labels if s >= t and y)
        fp = sum(1 for s, y in scored_labels if s >= t and not y)
        fn = sum(1 for s, y in scored_labels if s < t and y)
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        if f1 > best["f1"]:
            best = {"threshold": t, "f1": round(f1, 3), "precision": round(p, 3), "recall": round(r, 3), "n": len(scored_labels)}
    return best


def load_threshold(data_dir: Path, default: float) -> float:
    p = data_dir / "filter_threshold.json"
    return json.loads(p.read_text())["threshold"] if p.exists() else default
