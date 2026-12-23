"""Per-million-token prices used to turn recorded usage into cost. Unknown models cost 0 and are flagged."""

from __future__ import annotations

from dataclasses import dataclass

from .providers import Usage


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float


PRICES: dict[str, Price] = {
    "claude-opus-5-6": Price(4.00, 20.00, 0.20, 5.00),
    "claude-opus-5-5": Price(4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-6": Price(2.00, 10.00, 0.10, 2.50),
    "claude-sonnet-5-5": Price(2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01, 0.125),
    "claude-opus-4-8": Price(5.00, 25.00, 0.50, 6.25),
}


def cost_usd(model: str, usage: Usage) -> float | None:
    """None when the model is not in the table, so an unknown model shows up as "cost unknown", never as free."""
    price = PRICES.get(model)
    if price is None:
        return None
    per_million = (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    )
    return round(per_million / 1_000_000, 6)
