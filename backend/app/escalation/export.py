"""The CSV export of the results: a few ``#`` header lines (currency, contract value, base
month, lag, fixed portion, threshold with its mode, cap, then one line per index with its weight
and base value), then one row per payment period. UTF-8 with a BOM so Excel opens Arabic text
correctly; a figure that is not available is an empty cell."""

import csv
import io
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from app.escalation.schemas import EscalationView

Lang = Literal["en", "ar"]

_BOM: Final = "\ufeff"
_CENT: Final = Decimal("0.01")

_LABELS: Final[dict[Lang, dict[str, str]]] = {
    "en": {
        "currency": "currency",
        "contract_value": "contract_value",
        "base_month": "base_month",
        "lag_months": "lag_months",
        "fixed_portion": "fixed_portion",
        "threshold": "threshold",
        "cap": "cap",
        "none": "none",
        "mode_excess": "excess only",
        "mode_full": "full amount",
        "month": "month",
        "amount": "amount",
        "pn": "pn",
        "factor": "factor",
        "adjustment": "adjustment",
        "cumulative": "cumulative",
        "provisional": "provisional",
        "capped": "capped",
        "revision": "revision",
        "yes": "yes",
        "no": "no",
    },
    "ar": {
        "currency": "العملة",
        "contract_value": "قيمة العقد",
        "base_month": "الشهر الأساسي",
        "lag_months": "أشهر التأخير",
        "fixed_portion": "الجزء الثابت",
        "threshold": "العتبة",
        "cap": "الحد الأقصى",
        "none": "لا يوجد",
        "mode_excess": "الزيادة فقط",
        "mode_full": "المبلغ كاملاً",
        "month": "الشهر",
        "amount": "المبلغ",
        "pn": "معامل السعر Pn",
        "factor": "نسبة التعديل",
        "adjustment": "التعديل",
        "cumulative": "التراكمي",
        "provisional": "مؤقت",
        "capped": "بلغ الحد الأقصى",
        "revision": "التعديل اللاحق",
        "yes": "نعم",
        "no": "لا",
    },
}


def _safe(name: str) -> str:
    """A user-entered name that a spreadsheet would read as a formula gets a leading quote."""
    return "'" + name if name[:1] in ("=", "+", "-", "@", "\t", "\r") else name


def _month(m: date) -> str:
    return f"{m.year:04d}-{m.month:02d}"


def _text(value: Decimal | None) -> str:
    return "" if value is None else str(value)


def _money(value: Decimal | None) -> str:
    return "" if value is None else str(value.quantize(_CENT))


def export_csv(view: EscalationView, lang: Lang) -> bytes:
    """The CSV of ``view`` (which must have its setup and results) in ``lang``. The column of
    each index holds its value Iᵢn at the period's index month."""
    label = _LABELS[lang]
    contract, results = view.contract, view.results
    assert contract is not None
    assert results is not None
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    if contract.threshold_pct is None:
        threshold = label["none"]
    else:
        mode = label["mode_full" if contract.threshold_mode == "full" else "mode_excess"]
        threshold = f"{contract.threshold_pct}% ({mode})"
    cap = label["none"] if contract.cap_pct is None else f"{contract.cap_pct}%"
    for key, value in (
        ("currency", contract.currency),
        ("contract_value", contract.contract_value),
        ("base_month", contract.base_month.isoformat()),
        ("lag_months", contract.lag_months),
        ("fixed_portion", contract.fixed_portion),
        ("threshold", threshold),
        ("cap", cap),
    ):
        writer.writerow([f"# {label[key]}: {value}"])
    for item in view.items:
        name = _safe(item.name_ar if lang == "ar" else item.name_en)
        writer.writerow([f"# {name}: {item.weight}, {_text(item.base_value)}"])
    writer.writerow(
        [label["month"], label["amount"]]
        + [_safe(item.name_ar if lang == "ar" else item.name_en) for item in view.items]
        + [
            label["pn"],
            label["factor"],
            label["adjustment"],
            label["cumulative"],
            label["provisional"],
            label["capped"],
            label["revision"],
        ]
    )
    for p in results.periods:
        writer.writerow(
            [_month(p.month), _money(p.amount)]
            + [_text(p.index_values.get(item.series_id)) for item in view.items]
            + [
                _text(p.pn),
                _text(p.factor),
                _money(p.adjustment),
                _money(p.cumulative),
                label["yes"] if p.provisional else label["no"],
                label["yes"] if p.capped else label["no"],
                _money(p.revision),
            ]
        )
    return (_BOM + out.getvalue()).encode("utf-8")
