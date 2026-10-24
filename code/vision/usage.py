"""Token and cost accounting for the vision model, for evaluation/usage_report.md."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

# USD per million tokens at the paid-tier list price: (input, output including thinking tokens), through 2026-12-31.
# Source: https://ai.google.dev/gemini-api/docs/pricing. The free tier bills nothing, but the list price is the
# honest estimate of what the same work costs.
PRICES = {"gemini-3.8-flash": (0.75, 3.75)}


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    thought_tokens: int = 0  # hidden reasoning tokens; billed as output
    cached_tokens: int = 0

    @property
    def billable_output_tokens(self) -> int:
        return self.output_tokens + self.thought_tokens

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.billable_output_tokens

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.thought_tokens + other.thought_tokens,
            self.cached_tokens + other.cached_tokens,
        )

    def to_json(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "thought_tokens": self.thought_tokens,
            "cached_tokens": self.cached_tokens,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Usage":
        return cls(*(int(data.get(name, 0)) for name in ("input_tokens", "output_tokens", "thought_tokens", "cached_tokens")))


def estimate_cost(model: str, usage: Usage) -> float | None:
    """List-price cost in USD, or None when the model has no known price."""
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (usage.input_tokens * price_in + usage.billable_output_tokens * price_out) / 1_000_000


@dataclass(slots=True)
class ModelTotals:
    provider: str
    model: str
    images: int = 0
    calls: int = 0
    usage: Usage = field(default_factory=Usage)

    @property
    def cost(self) -> float | None:
        return estimate_cost(self.model, self.usage)


def summarize(recordings: Iterable) -> list[ModelTotals]:
    """One total per (provider, model) over recordings. A call is every answer the model gave, repairs included."""
    totals: dict[tuple[str, str], ModelTotals] = {}
    for r in recordings:
        t = totals.setdefault((r.provider, r.model), ModelTotals(r.provider, r.model))
        t.images += 1
        t.calls += r.attempts
        t.usage = t.usage + r.usage
    return sorted(totals.values(), key=lambda t: (t.provider, t.model))
