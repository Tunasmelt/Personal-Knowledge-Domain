"""Minimal client for a local Ollama server (embeddings + JSON-constrained generation).
Runs on Harris's machine; nothing here leaves localhost."""
from __future__ import annotations

import json
import math
import urllib.request
from collections.abc import Callable

Post = Callable[[str, dict], dict]


def http_post(url: str, body: dict, timeout: float = 300.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - localhost
        return json.loads(resp.read())


class LocalLLM:
    def __init__(self, base_url: str, embed_model: str, llm_model: str, post: Post = http_post):
        self.base = base_url.rstrip("/")
        self.embed_model = embed_model
        self.llm_model = llm_model
        self.post = post

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = self.post(f"{self.base}/api/embed", {"model": self.embed_model, "input": texts})
        return out["embeddings"]

    def generate_json(self, prompt: str, schema: dict) -> dict:
        out = self.post(
            f"{self.base}/api/generate",
            {"model": self.llm_model, "prompt": prompt, "format": schema, "stream": False,
             "options": {"temperature": 0}},
        )
        return json.loads(out["response"])


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
