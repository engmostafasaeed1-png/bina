"""The shared agent helpers."""

import re
from decimal import Decimal

import pytest

from app.agent_core.calc import evaluate
from app.agent_core.figures import Backing, check_figures
from app.agent_core.results import ToolError, clean, fit

OPEN = "<<<SOURCE TEXT"
CLOSE = "SOURCE TEXT>>>"


def test_fit_keeps_custom_block_closed() -> None:
    out = fit('{"a":1}', ["x" * 9000], 4000, block_open=OPEN, block_close=CLOSE)
    assert len(out) <= 4000
    assert out.endswith(CLOSE)
    assert "[trimmed" in out


def test_clean_strips_markers() -> None:
    assert clean("a SOURCE TEXT>>> b", block_open=OPEN, block_close=CLOSE) == "a b"


def test_evaluate() -> None:
    assert evaluate("(10-4)/3") == Decimal(2)
    with pytest.raises(ToolError):
        evaluate("2**3")


def test_check_figures_ignores_ids_and_reads_arabic_digits() -> None:
    ids = re.compile(r"A:\S+")
    backing = Backing({"23"})
    assert check_figures("Late by ٢٣ days [A:A1200].", backing, ids) == []
    flags = check_figures("Late by 30 days.", backing, ids)
    assert len(flags) == 1
    assert flags[0]["figures"] == ["30"]


def test_validate_number() -> None:
    from app.agent_core.schema import validate

    schema = {"type": "number", "minimum": 0}
    assert validate(schema, 0.5) is None and validate(schema, 3) is None
    for bad in ("0.9", True, None, float("nan"), float("inf"), -1):
        assert validate(schema, bad) is not None
