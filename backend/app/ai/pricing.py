"""Estimated cost of a model call, in US dollars, for the monthly spend cap.

Prices are USD per million input and output tokens, as of 2026-11-03, from
https://platform.claude.com/docs/en/about-claude/pricing (checked against the bundled
claude-api reference cached that day). Update them when Anthropic's prices change.
"""

from decimal import Decimal
from typing import Final

_MILLION: Final = Decimal(1_000_000)

PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-5": (Decimal(2), Decimal(10)),
    # up to HAIKU_TIER_TOKENS input tokens; above that the whole call is billed at the long tier
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}
HAIKU_MODEL: Final = "claude-haiku-5-5"
HAIKU_TIER_TOKENS: Final = 100_000
HAIKU_LONG_PRICES: Final = (Decimal("0.50"), Decimal("2.50"))
# A model we have no price for (a new fallback model, say) is estimated at the highest price,
# so the cap errs on the side of stopping early.
_HIGHEST: Final = (
    max(p[0] for p in (*PRICES.values(), HAIKU_LONG_PRICES)),
    max(p[1] for p in (*PRICES.values(), HAIKU_LONG_PRICES)),
)
# "scripted-demo" is the demo company's backend (app.demo.scripted): it calls no model.
_FREE_MODELS: Final = frozenset({"fake", "scripted", "scripted-demo", "unavailable"})


def _prices(model: str, in_tokens: int) -> tuple[Decimal, Decimal]:
    if model in _FREE_MODELS:
        return Decimal(0), Decimal(0)
    # A dated id such as "claude-sonnet-5-5-20261101" prices as its family; longest name first.
    family = next(
        (name for name in sorted(PRICES, key=len, reverse=True) if model.startswith(name)), None
    )
    if family is None:
        return _HIGHEST
    if family == HAIKU_MODEL and in_tokens > HAIKU_TIER_TOKENS:
        return HAIKU_LONG_PRICES
    return PRICES[family]


def estimate_usd(model: str, in_tokens: int, out_tokens: int) -> Decimal:
    """The estimated cost of one call, priced by the model that actually answered."""
    in_price, out_price = _prices(model, in_tokens)
    return (in_price * in_tokens + out_price * out_tokens) / _MILLION
