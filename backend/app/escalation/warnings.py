"""The three warnings of an escalation setup: the threshold crossed by the latest period, an
index value that is missing, and the cumulative approaching the cap. Pure: they read a
calculation, never the database."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from app.escalation.calc import Calculation, Formula

WarningKind = Literal["threshold_crossed", "index_missing", "cap_near"]
Severity = Literal["info", "warn"]

_ONE: Final = Decimal(1)
_HUNDRED: Final = Decimal(100)
_NEAR: Final = Decimal("0.9")
_PN_PLACES: Final = Decimal("0.000001")
_PERCENT: Final = Decimal("0.01")


@dataclass(frozen=True)
class Warning:  # noqa: A001 - the name the escrow warnings use too
    kind: WarningKind
    severity: Severity
    month: date | None = None
    figures: dict[str, str] = field(default_factory=dict)


def _names(ids: tuple[uuid.UUID, ...], series_names: Mapping[uuid.UUID, str]) -> str:
    return ", ".join(series_names.get(sid, str(sid)) for sid in ids)


def warnings_for(
    calc: Calculation, formula: Formula, series_names: Mapping[uuid.UUID, str]
) -> list[Warning]:
    """The warnings of ``calc``, in the order threshold, missing values, cap. The forecast
    never raises one: only the actual periods count."""
    found: list[Warning] = []

    if formula.threshold_pct is not None:
        latest = next((p for p in reversed(calc.periods) if p.pn is not None), None)
        if latest is not None and latest.pn is not None:
            move = abs(latest.pn - _ONE) * _HUNDRED
            if move > formula.threshold_pct:
                found.append(
                    Warning(
                        "threshold_crossed",
                        "warn",
                        latest.month,
                        {
                            "pn": str(latest.pn.quantize(_PN_PLACES)),
                            "move_pct": str(move.quantize(_PERCENT)),
                            "threshold_pct": str(formula.threshold_pct),
                        },
                    )
                )

    if calc.base_missing:
        found.append(
            Warning(
                "index_missing",
                "info",
                formula.base_month,
                {"series": _names(calc.base_missing, series_names)},
            )
        )
    else:
        found.extend(
            Warning("index_missing", "info", p.month, {"series": _names(p.missing, series_names)})
            for p in calc.periods
            if p.missing
        )

    if calc.cap_amount is not None and abs(calc.cumulative) >= calc.cap_amount * _NEAR:
        used = abs(calc.cumulative) / calc.cap_amount * _HUNDRED
        found.append(
            Warning(
                "cap_near",
                "warn",
                None,
                {
                    "cumulative": str(calc.cumulative),
                    "cap_amount": str(calc.cap_amount),
                    "used_pct": str(used.quantize(_PERCENT)),
                },
            )
        )
    return found
