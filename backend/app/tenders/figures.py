"""Figure extraction shared by the draft checks (``deep_jobs.check_draft``) and the agent's figure
check (spec 5.8.4).

A figure is a run of digits with an optional decimal part. Arabic-Indic and Persian digits are
read as ASCII digits, thousands separators (``,`` and ``٬``) between groups of three are
dropped, the Arabic decimal separator ``٫`` is a point, and trailing decimal zeros are dropped,
so ``١٬٢٥٠٫٥٠`` and ``1,250.50`` are both ``1250.5``.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import Final

NUMBER: Final = re.compile(r"\d+(?:\.\d+)?")
DIGITS: Final = {ord(c): str(n) for n, c in enumerate("٠١٢٣٤٥٦٧٨٩")} | {
    ord(c): str(n) for n, c in enumerate("۰۱۲۳۴۵۶۷۸۹")
}
_THOUSANDS: Final = re.compile(r"(?<=\d)[,٬](?=\d{3}(?!\d))")


def normalise(text: str) -> str:
    """``text`` with ASCII digits, no thousands separators and ``.`` as the decimal point.
    Only separators are removed, so a figure keeps its place in the text."""
    text = text.translate(DIGITS)
    text = _THOUSANDS.sub("", text)
    return text.replace("٫", ".")


def _plain(number: str) -> str:
    return number.rstrip("0").rstrip(".") if "." in number else number


def figure_list(text: str) -> list[str]:
    """The figures in ``text``, in order (see the module notes)."""
    return [_plain(n) for n in NUMBER.findall(normalise(text))]


def numbers(text: str) -> set[str]:
    """The figures in ``text`` as a set (see the module notes)."""
    return set(figure_list(text))


def _places(figure: str) -> int:
    return len(figure.split(".", 1)[1]) if "." in figure else 0


class Backing:
    """The numbers that back an answer's figures. A figure is backed when some number, rounded
    to the figure's own decimal places (half up), equals it."""

    def __init__(self, sources: set[str]) -> None:
        self._sources: list[Decimal] = []
        for source in sources:
            try:
                self._sources.append(Decimal(source))
            except InvalidOperation:  # pragma: no cover - NUMBER only matches decimals
                continue
        self._rounded: dict[int, set[Decimal]] = {}

    def _at(self, places: int) -> set[Decimal]:
        found = self._rounded.get(places)
        if found is None:
            step = Decimal(1).scaleb(-places)
            found = set()
            with localcontext() as context:
                context.prec = 80
                for source in self._sources:
                    try:
                        found.add(source.quantize(step, rounding=ROUND_HALF_UP))
                    except InvalidOperation:
                        continue
            self._rounded[places] = found
        return found

    def backs(self, figure: str) -> bool:
        try:
            value = Decimal(figure)
        except InvalidOperation:
            return False
        return value in self._at(_places(figure))
