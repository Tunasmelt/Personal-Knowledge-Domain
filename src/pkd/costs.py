"""Per-run spend tracking. Prices are USD per million tokens (Anthropic first-party list prices,
checked 2026-12-20; update here if they change)."""
from __future__ import annotations

from dataclasses import dataclass, field

PRICES = {
    # model: (input, output, cache_read)
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
_WORST = max(PRICES.values())


class BudgetExceeded(RuntimeError):
    pass


def call_cost(model: str, usage) -> float:
    """Cost of one response from its usage block. Unknown models are priced at the most expensive rate."""
    inp, out, cread = PRICES.get(model, _WORST)
    g = (lambda k: getattr(usage, k, None) or 0) if not isinstance(usage, dict) else (lambda k: usage.get(k) or 0)
    cache_write = g("cache_creation_input_tokens")
    return (g("input_tokens") * inp + cache_write * inp * 1.25 + g("cache_read_input_tokens") * cread
            + g("output_tokens") * out) / 1_000_000


@dataclass
class Budget:
    max_usd: float
    spent: float = 0.0
    calls: list[tuple[str, float]] = field(default_factory=list)

    def check(self, label: str):
        if self.spent >= self.max_usd:
            raise BudgetExceeded(f"budget ${self.max_usd:.2f} reached before {label} (spent ${self.spent:.4f})")

    def add(self, label: str, model: str, usage) -> float:
        c = call_cost(model, usage)
        self.spent += c
        self.calls.append((label, round(c, 6)))
        return c
