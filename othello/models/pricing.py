"""Estimated cost of model calls, in US dollars per million tokens.

Local models cost nothing to call. Claude prices come from Anthropic's
published price table as cached on 2026-11-03; prices change, so check the
provider's pricing page. Othello ships no Gemini or OpenAI prices because they
could not be verified when this was written: add them in Settings, or their
calls are counted with an unknown cost.
"""

from __future__ import annotations

# (input $/1M tokens, output $/1M tokens)
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "anthropic/claude-fable-5-2": (8.00, 40.00),
    "anthropic/claude-opus-5-5": (4.00, 20.00),
    "anthropic/claude-opus-5": (5.00, 25.00),
    "anthropic/claude-sonnet-5-5": (2.00, 10.00),
    "anthropic/claude-sonnet-5": (2.00, 10.00),
    "anthropic/claude-haiku-5-5": (0.10, 0.50),
    "anthropic/claude-haiku-4-5": (1.00, 5.00),
}
LOCAL_PROVIDERS = ("ollama", "openai_compat")


def price_for(provider: str, model: str, overrides: dict | None = None) -> tuple[float, float] | None:
    key = f"{provider}/{model}"
    table = {**DEFAULT_PRICES, **{k: tuple(v) for k, v in (overrides or {}).items()}}
    if key in table:
        return table[key]  # type: ignore[return-value]
    return None


def estimate_cost(provider: str, model: str, input_tokens: int | None, output_tokens: int | None,
                  *, is_local: bool, overrides: dict | None = None) -> float | None:
    """Dollars for one call, 0 for local models, None when the price is unknown."""
    if is_local:
        return 0.0
    price = price_for(provider, model, overrides)
    if price is None:
        return None
    return ((input_tokens or 0) * price[0] + (output_tokens or 0) * price[1]) / 1_000_000
