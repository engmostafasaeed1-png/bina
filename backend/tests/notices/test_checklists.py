"""Built-in notice checklists: load, are marked unverified, and cover the required clauses."""

from pathlib import Path
from typing import get_args

import pytest
import yaml

from app.notices.calendar import Period
from app.notices.checklists import (
    CHECKLIST_DIR,
    FAMILIES,
    IMMEDIATE_PERIOD,
    ChecklistItem,
    _item,
    checklist_for_form,
    checklist_owed_by,
    load_checklist,
    parse_typical_period,
)
from app.notices.sides import PartyLabel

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
            if item.typical_period not in (None, IMMEDIATE_PERIOD):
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


def test_saudi_items_say_how_they_were_checked() -> None:
    # Checked against the 1441H MoF form by software, pending the owner's reviewer: the header
    # says so, and items taken from the law rather than the form are flagged one by one.
    header = Path(CHECKLIST_DIR, "saudi_public_works.yaml").read_text(encoding="utf-8")
    assert "checked against the 1441H MoF form by software" in " ".join(header.split())
    checklist = load_checklist("saudi_public_works")
    assert checklist.verified is False and checklist.verified_by is None
    assert all(item.note for item in checklist.items)
    from_law = {i.key for i in checklist.items if "Not in the form — check" in (i.note or "")}
    assert from_law == {"sp_delay_penalty_objection", "sp_grievance"}


def test_forms_map_to_families() -> None:
    for form in FORMS:
        checklist = checklist_for_form(form)
        assert checklist is not None
        assert form.startswith(checklist.family)
    assert checklist_for_form("other") is None


def test_typical_period_in_hours() -> None:
    assert parse_typical_period("24 hours") == Period(24, "hours")


@pytest.mark.parametrize(
    "bad",
    ["28", "28 weeks", "x calendar_days", "1 months", "0 calendar_days", "24 hours hijri"],
)
def test_bad_typical_period_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_typical_period(bad)


def _all_items() -> list[tuple[str, ChecklistItem]]:
    return [(f, i) for f in FAMILIES for i in load_checklist(f).items]


def test_every_item_has_owed_by_party() -> None:
    for family in FAMILIES:
        raw = yaml.safe_load(Path(CHECKLIST_DIR, f"{family}.yaml").read_text(encoding="utf-8"))
        assert all(entry.get("owed_by_party") for entry in raw["items"]), family
    for _, item in _all_items():
        assert item.owed_by_party in get_args(PartyLabel), item.key


def test_unknown_or_missing_owed_by_party_rejected() -> None:
    base = {"key": "k", "clause_ref": "1", "title": "t", "kind": "claim"}
    with pytest.raises(ValueError):
        _item({**base, "owed_by_party": "tribunal"})
    with pytest.raises(ValueError):
        _item(base)


def test_items_for_employer_role() -> None:
    owed = checklist_owed_by("fidic_2017_red", "employer")
    assert owed["f17_claim_notice"] == "us"  # 20.2.1, either party
    assert owed["f17_interim_payment"] == "us"  # 14.7
    assert owed["f17_engineer_initial_response"] == "us"  # the Engineer is the developer's own
    assert owed["f17_delayed_drawings"] == "other_side"  # contractor-only
    assert checklist_owed_by("fidic_2017_red", "employer_agent") == owed
    assert checklist_owed_by("fidic_1999_red", "employer")["f99_dab_decision"] == "other_side"


def test_items_for_contractor_role_unchanged() -> None:
    for form in FORMS:
        checklist = checklist_for_form(form)
        assert checklist is not None
        owed = checklist_owed_by(form, "contractor")
        assert list(owed) == [i.key for i in checklist.items]
    expected = {
        "fidic_2017_red": {
            "f17_claim_notice": "us",
            "f17_change_in_laws": "us",
            "f17_interim_certificate": "other_side",
            "f17_interim_payment": "other_side",
            "f17_engineer_determination": "other_side",
        },
        "fidic_1999_red": {
            "f99_change_in_legislation": "us",
            "f99_interim_certificate": "other_side",
            "f99_interim_payment": "other_side",
            "f99_engineer_response": "other_side",
        },
        "saudi_public_works": {
            "sp_suspension_by_agency": "us",
            "sp_extension_request": "us",
        },
    }
    for form, keys in expected.items():
        owed = checklist_owed_by(form, "contractor")
        for key, side in keys.items():
            assert owed[key] == side, key
    assert checklist_owed_by("other", "contractor") == {}
    contractor = checklist_owed_by("fidic_2017_red", "contractor")
    assert contractor["f17_interim_payment"] == "other_side"
    assert contractor["f17_engineer_initial_response"] == "other_side"
    assert contractor["f17_claim_notice"] == "us"


def _item_of(family: str, key: str) -> ChecklistItem:
    item = load_checklist(family).item(key)
    assert item is not None, key
    return item


@pytest.mark.parametrize(
    ("family", "key", "clause", "kind", "period", "party"),
    [
        (
            "fidic_2017",
            "f17_interim_certificate",
            "14.6",
            "reply_to_received",
            "28 calendar_days",
            "engineer",
        ),
        (
            "fidic_2017",
            "f17_interim_payment",
            "14.7",
            "reply_to_received",
            "56 calendar_days",
            "employer",
        ),
        (
            "fidic_1999",
            "f99_interim_certificate",
            "14.6",
            "reply_to_received",
            "28 calendar_days",
            "engineer",
        ),
        (
            "fidic_1999",
            "f99_interim_payment",
            "14.7(b)",
            "reply_to_received",
            "56 calendar_days",
            "employer",
        ),
    ],
)
def test_new_items_present_with_periods(
    family: str, key: str, clause: str, kind: str, period: str, party: str
) -> None:
    item = _item_of(family, key)
    assert (item.clause_ref, item.kind, item.typical_period, item.owed_by_party) == (
        clause,
        kind,
        period,
        party,
    )
    assert load_checklist(family).verified is False


def test_existing_determination_and_response_items_gain_their_party() -> None:
    # F16: f17 3.7.3 and f99 20.1 already exist; no duplicate is added.
    assert _item_of("fidic_2017", "f17_engineer_determination").owed_by_party == "engineer"
    assert _item_of("fidic_2017", "f17_engineer_determination").typical_period == "42 calendar_days"
    assert _item_of("fidic_1999", "f99_engineer_response").owed_by_party == "engineer"
    assert _item_of("fidic_1999", "f99_engineer_response").typical_period == "42 calendar_days"
    assert [i.key for i in load_checklist("fidic_2017").items if i.clause_ref == "3.7.3"] == []
    assert _item_of("fidic_1999", "f99_dab_decision").owed_by_party == "board"
    assert _item_of("fidic_2017", "f17_daab_referral").owed_by_party == "either"
    assert _item_of("fidic_2017", "f17_claim_notice").owed_by_party == "either"
    assert _item_of("saudi_public_works", "sp_suspension_by_agency").owed_by_party == "contractor"


@pytest.mark.parametrize(
    ("key", "clause", "kind", "period", "party"),
    [
        ("sp_force_majeure", "20 (ثانياً)", "notice_to_send", "immediately", "either"),
        ("sp_site_conditions", "26", "notice_to_send", "10 working_days", "contractor"),
        ("sp_setting_out_error", "28", "notice_to_send", "5 working_days", "contractor"),
        ("sp_hidden_defects", "29", "notice_to_send", "10 working_days", "contractor"),
        ("sp_test_attendance_notice", "57 (ثالثاً)", "notice_to_send", "24 hours", "engineer"),
        ("sp_extension_request", "64 (ثانياً)(أ)", "claim", None, "contractor"),
        (
            "sp_extension_report",
            "64 (ثانياً)(أ)",
            "reply_to_received",
            "21 working_days",
            "engineer",
        ),
        ("sp_site_handover_delay", "73 (أ)", "notice_to_send", None, "contractor"),
        ("sp_suspension_by_agency", "73 (ب)", "notice_to_send", None, "contractor"),
        (
            "sp_default_warning_reply",
            "72 (ثانياً)(أ)",
            "reply_to_received",
            "15 working_days",
            "contractor",
        ),
        ("sp_additional_cost_claim", "78 (ثالثاً)(أ)", "claim", "60 working_days", "contractor"),
    ],
)
def test_saudi_items_follow_the_mof_form(
    key: str, clause: str, kind: str, period: str | None, party: str
) -> None:
    item = _item_of("saudi_public_works", key)
    assert (item.clause_ref, item.kind, item.typical_period, item.owed_by_party) == (
        clause,
        kind,
        period,
        party,
    )


def test_saudi_lists_the_agency_side_too() -> None:
    # The agency's own periods (and its representative's) are listed now, not handed off.
    owed = checklist_owed_by("saudi_public_works", "contractor")
    assert len(owed) >= 30
    for key in ("sp_acceptance_committee", "sp_invoice_approval", "sp_handover_after_notice"):
        assert owed[key] == "other_side", key
    assert checklist_owed_by("saudi_public_works", "employer")["sp_invoice_approval"] == "us"


def test_interim_certificate_does_not_chain_to_payment() -> None:
    for family, cert, pay in (
        ("fidic_2017", "f17_interim_certificate", "f17_interim_payment"),
        ("fidic_1999", "f99_interim_certificate", "f99_interim_payment"),
    ):
        items = {i.key: i for i in load_checklist(family).items}
        assert items[cert].follow_on == ()
        assert items[pay].follow_on == ()


def test_change_in_law_and_agency_suspension_labels() -> None:
    assert _party("fidic_2017", "f17_change_in_laws") == "either"
    assert _party("fidic_1999", "f99_change_in_legislation") == "either"
    assert _party("saudi_public_works", "sp_suspension_by_agency") == "contractor"


def _party(family: str, key: str) -> str:
    return next(i.owed_by_party for i in load_checklist(family).items if i.key == key)
