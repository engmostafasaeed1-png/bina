"""Estimated cost of a model call, in US dollars, for the token-use records and the spend cap.

Every provider row carries its own prices (USD per million input and output tokens; ``0`` for a
free model), and a call is priced with the prices of the provider that answered it. The table
below is Claude's default: it prices calls in the ``claude`` backend mode, where there is no
provider row, and it is what the migration gave the first ``Claude`` provider row.

Claude prices as of 2026-11-03, from https://platform.claude.com/docs/en/about-claude/pricing
(checked against the bundled claude-api reference cached that day). Update them when
Anthropic's prices change.
"""

from decimal import Decimal
from typing import Final

_MILLION: Final = Decimal(1_000_000)

PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-5": (Decimal(2), Decimal(10)),
    # up to 100K input tokens; above that Anthropic bills the whole call at a long tier
    # (0.50 / 2.50), which a flat per-provider price does not model
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}
# A model we have no price for (a new fallback model, say) is estimated at the highest price,
# so the cap errs on the side of stopping early.
_HIGHEST: Final = (max(p[0] for p in PRICES.values()), max(p[1] for p in PRICES.values()))
# "scripted-demo" is the demo company's backend (app.demo.scripted): it calls no model.
_FREE_MODELS: Final = frozenset({"fake", "scripted", "scripted-demo", "unavailable"})
_FREE: Final = (Decimal(0), Decimal(0))
# Claude's web search fee: USD 10 per 1,000 searches, billed on top of the call's tokens.
WEB_SEARCH_USD: Final = Decimal("0.01")


def claude_default_prices(model: str) -> tuple[Decimal, Decimal]:
    """Claude's (input, output) price for ``model``; the highest when the model is unknown."""
    if model in _FREE_MODELS:
        return _FREE
    # A dated id such as "claude-sonnet-5-5-20261101" prices as its family; longest name first.
    family = next(
        (name for name in sorted(PRICES, key=len, reverse=True) if model.startswith(name)), None
    )
    return _HIGHEST if family is None else PRICES[family]


def estimate_usd(
    price_in: Decimal, price_out: Decimal, in_tokens: int, out_tokens: int, searches: int = 0
) -> Decimal:
    """The estimated cost of one call at the given prices (USD per million tokens), plus
    ``WEB_SEARCH_USD`` for each web search it ran."""
    return (price_in * in_tokens + price_out * out_tokens) / _MILLION + WEB_SEARCH_USD * searches
