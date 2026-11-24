"""The frontend's embedded Umm al-Qura table must be the backend's own (hijridate) table.

``frontend/lib/hijri.ts`` converts dates with a copy of the table so that ``formatDual`` equals
``format_dual``. If hijridate's data changes (a lock upgrade), this fails until the table is
regenerated with ``scripts/gen_hijri_table.py``.
"""

import importlib.util
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
HIJRI_TS = BACKEND.parent / "frontend" / "lib" / "hijri.ts"
GENERATOR = BACKEND / "scripts" / "gen_hijri_table.py"


def _generator() -> object:
    spec = importlib.util.spec_from_file_location("gen_hijri_table", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _frontend_table() -> tuple[int, str]:
    source = HIJRI_TS.read_text(encoding="utf-8")
    first = re.search(r"const FIRST_DAY = (-?\d+);", source)
    block = re.search(r"const MONTH_LENGTHS = \[(.*?)\]\.join\(\"\"\);", source, re.DOTALL)
    assert first is not None and block is not None, "table not found in frontend/lib/hijri.ts"
    return int(first.group(1)), "".join(re.findall(r'"([0-9]+)"', block.group(1)))


def test_frontend_hijri_table_equals_hijridate() -> None:
    gen = _generator()
    first_day, digits = _frontend_table()
    expected_first: int = gen.first_day()  # type: ignore[attr-defined]
    expected_digits: str = gen.month_length_digits()  # type: ignore[attr-defined]
    assert first_day == expected_first
    assert len(digits) == len(expected_digits) == (1500 - 1343 + 1) * 12
    assert digits == expected_digits, "regenerate with scripts/gen_hijri_table.py"


def test_generator_prints_the_frontend_lines() -> None:
    gen = _generator()
    lines: list[str] = gen.ts_lines()  # type: ignore[attr-defined]
    source = HIJRI_TS.read_text(encoding="utf-8")
    assert "\n".join(lines) in source.replace("\r\n", "\n")
