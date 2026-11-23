"""Built-in notice checklists: load, are marked unverified, and cover the required clauses."""

from pathlib import Path

import pytest
import yaml

from app.notices.calendar import Period
from app.notices.checklists import (
    CHECKLIST_DIR,
    FAMILIES,
    checklist_for_form,
    load_checklist,
    parse_typical_period,
)

FORMS = [
    "fidic_1999_red",
    "fidic_1999_yellow",
    "fidic_1999_silver",
    "fidic_2017_red",
    "fidic_2017_yellow",
    "fidic_2017_silver",
    "saudi_public_works",
]


def test_checklists_load_and_are_unverified() -> None:
    assert sorted(FAMILIES) == ["fidic_1999", "fidic_2017", "saudi_public_works"]
    for family in FAMILIES:
        raw = yaml.safe_load(Path(CHECKLIST_DIR, f"{family}.yaml").read_text(encoding="utf-8"))
        assert raw["verified"] is False
        assert raw["verified_by"] is None
        checklist = load_checklist(family)
        assert checklist.verified is False
        assert checklist.verified_by is None
        assert len(checklist.items) >= 7
        keys = [item.key for item in checklist.items]
        assert len(keys) == len(set(keys))
        for item in checklist.items:
            assert item.kind in ("notice_to_send", "claim", "reply_to_received")
            assert item.title and item.clause_ref
            assert set(item.follow_on) <= set(keys), item.key
            if item.typical_period is not None:
                assert isinstance(parse_typical_period(item.typical_period), Period)


def _periods(family: str) -> dict[str, set[str | None]]:
    found: dict[str, set[str | None]] = {}
    for item in load_checklist(family).items:
        found.setdefault(item.clause_ref, set()).add(item.typical_period)
    return found


def test_fidic_2017_has_the_required_clauses() -> None:
    periods = _periods("fidic_2017")
    assert "28 calendar_days" in periods["20.2.1"]
    assert "84 calendar_days" in periods["20.2.4"]
    assert "1 months gregorian" in periods["20.2.6"]
    assert "42 calendar_days" in periods["3.7.2"]
    assert "14 calendar_days" in periods["18.2"]
    for ref in ("8.5", "13.3.1", "1.9", "4.12", "16.1"):
        assert any(r == ref or r.startswith(ref + ".") for r in periods), ref
    claim = next(i for i in load_checklist("fidic_2017").items if i.clause_ref == "20.2.1")
    assert claim.follow_on == ("f17_detailed_claim",)


def test_fidic_1999_has_the_required_clauses() -> None:
    periods = _periods("fidic_1999")
    assert {"28 calendar_days", "42 calendar_days"} <= periods["20.1"]
    for ref in ("8.4", "1.9", "4.12", "13.7", "16.1", "19.2"):
        assert ref in periods, ref
    assert "14 calendar_days" in periods["19.2"]


def test_saudi_unsure_items_are_flagged() -> None:
    # No Saudi article number or period was confirmed against the official form (R10).
    checklist = load_checklist("saudi_public_works")
    assert all("unverified — check" in (item.note or "") for item in checklist.items)


def test_forms_map_to_families() -> None:
    for form in FORMS:
        checklist = checklist_for_form(form)
        assert checklist is not None
        assert form.startswith(checklist.family)
    assert checklist_for_form("other") is None


@pytest.mark.parametrize(
    "bad", ["28", "28 weeks", "x calendar_days", "1 months", "0 calendar_days"]
)
def test_bad_typical_period_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_typical_period(bad)
