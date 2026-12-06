"""Reason, error and warning codes, and the import report builder."""

import json
from pathlib import Path
from typing import get_args

from app.pmo import reasons
from app.pmo.report import MAX_SKIPPED_ROWS, MAX_UNMAPPED, FlagCode, ReportBuilder


def test_every_code_has_an_english_sentence() -> None:
    codes = (
        set(get_args(reasons.ReasonCode))
        | set(get_args(reasons.ImportErrorCode))
        | set(get_args(reasons.WarningCode))
        | set(get_args(reasons.RequestErrorCode))
        | set(get_args(reasons.EvReason))
        | set(get_args(reasons.CpiReason))
        | set(get_args(reasons.LinkWarningCode))
        | set(get_args(reasons.LinkErrorCode))
    )
    assert codes <= set(reasons.MESSAGES)
    assert set(reasons.MESSAGES) <= codes  # no message without a code
    assert all(m.strip().endswith((".", "?")) for m in reasons.MESSAGES.values())


def test_code_sets_are_the_ones_the_plan_names() -> None:
    assert set(get_args(reasons.ReasonCode)) == {
        "missing_required",
        "bad_date",
        "bad_amount",
        "duplicate_in_file",
        "other_project",
        "outside_period",
        "no_line_id",
        "unknown_activity",
        "unknown_wbs",
        "not_pdf",
        "attachment_too_large",
        "attachment_too_many_pages",
        "attachment_encrypted",
        "attachment_unmatched",
        "unmapped_doc_type",
        "cell_too_long",
        "unknown_unit",
        "unmapped_value",
    }
    assert set(get_args(reasons.ImportErrorCode)) == {
        "already_imported",
        "wrong_file_type",
        "too_large",
        "pmo_settings_incomplete",
        "profile_wrong_system",
        "choose_p6_project",
        "p6_project_mismatch",
        "no_data_date",
        "data_date_exists",
        "unexpected_table_order",
        "period_overlaps",
        "period_required",
        "mode_conflict",
        "not_tabular",
        "no_header",
        "link_exists",
        "internal_error",
        "interrupted",
        "escrow_not_set_up",
        "mapping_expired",
        "undone",
    }
    assert set(get_args(reasons.WarningCode)) == {
        "decoded_cp1256",
        "data_date_from_next_data_date",
        "data_date_option_ignored",
        "own_organisation_not_set",
        "no_erp_project_filter",
        "empty_snapshot",
        "period_ignored",
        "date_order_assumed",
    }


def test_empty_report_shape() -> None:
    assert ReportBuilder().to_json() == {
        "counts": {"imported": 0, "updated": 0, "unchanged": 0, "skipped": 0, "unmapped": 0},
        "skipped_by_reason": {},
        "skipped_rows": [],
        "unmapped": [],
        "warnings": [],
        "warning_details": {},
        "flags": {},
        "extra": {},
    }


def test_counts_reasons_warnings_flags_and_extra() -> None:
    report = ReportBuilder()
    report.imported(5)
    report.imported()
    report.updated(2)
    report.unchanged()
    report.skip(3, "bad_date", "finish")
    report.skip(9, "bad_date")
    report.skip(None, "other_project", "P-2")
    report.warn("decoded_cp1256")
    report.warn("decoded_cp1256")  # a warning shows once
    report.warn("no_erp_project_filter")
    report.flag("currency_mismatch", 2)
    report.flag("no_project_amount")
    report.extra("attachments_already_linked", 4)
    report.extra("attachments_already_linked")

    out = report.to_json()

    assert out["counts"] == {
        "imported": 6,
        "updated": 2,
        "unchanged": 1,
        "skipped": 3,
        "unmapped": 0,
    }
    assert out["skipped_by_reason"] == {"bad_date": 2, "other_project": 1}
    assert out["skipped_rows"] == [
        {"row": 3, "code": "bad_date", "detail": "finish"},
        {"row": 9, "code": "bad_date", "detail": None},
        {"row": None, "code": "other_project", "detail": "P-2"},
    ]
    assert out["warnings"] == ["decoded_cp1256", "no_erp_project_filter"]
    assert out["warning_details"] == {}
    assert out["flags"] == {"currency_mismatch": 2, "no_project_amount": 1}
    assert out["extra"] == {"attachments_already_linked": 5}


def test_skipped_rows_are_capped_but_counts_are_complete() -> None:
    report = ReportBuilder()
    for row in range(MAX_SKIPPED_ROWS + 250):
        report.skip(row, "bad_amount")

    out = report.to_json()

    assert MAX_SKIPPED_ROWS == 1000
    assert len(out["skipped_rows"]) == 1000
    assert out["skipped_rows"][0]["row"] == 0  # the first ones are kept
    assert out["skipped_rows"][-1]["row"] == 999
    assert out["counts"]["skipped"] == 1250
    assert out["skipped_by_reason"] == {"bad_amount": 1250}


def test_unmapped_pairs_counted_and_capped_and_rows_counted_once() -> None:
    report = ReportBuilder()
    report.unmapped("status", "Cancelled", row=2)
    report.unmapped("category", "X", row=2)  # the same row: one unmapped row, two pairs
    report.unmapped("status", "Cancelled", row=5)
    report.unmapped("status", "Void")  # no row given: counts as one row

    out = report.to_json()

    assert out["counts"]["unmapped"] == 3
    assert out["unmapped"] == [
        {"field": "status", "value": "Cancelled", "count": 2},
        {"field": "category", "value": "X", "count": 1},
        {"field": "status", "value": "Void", "count": 1},
    ]

    many = ReportBuilder()
    for n in range(MAX_UNMAPPED + 100):
        many.unmapped("type", f"v{n}", row=n)
    many.unmapped("type", "v0", row=MAX_UNMAPPED + 100)  # a kept pair keeps counting

    out = many.to_json()
    assert MAX_UNMAPPED == 500
    assert len(out["unmapped"]) == 500
    assert out["unmapped"][0] == {"field": "type", "value": "v0", "count": 2}
    assert out["counts"]["unmapped"] == MAX_UNMAPPED + 101  # complete, not capped


# The screens say every code in English and Arabic. They read the code list from this file, and
# a frontend test (tests/pmo-codes.test.ts) fails for a code without EN or AR text, so a code
# added here without screen text fails one of the two suites.
FRONTEND_CODES = Path(__file__).resolve().parents[3] / "frontend" / "lib" / "pmo-codes.json"


def test_frontend_code_list_matches_reasons() -> None:
    expected = {
        "reasons": list(get_args(reasons.ReasonCode)),
        "import_errors": list(get_args(reasons.ImportErrorCode)),
        "warnings": list(get_args(reasons.WarningCode)),
        "link_warnings": list(get_args(reasons.LinkWarningCode)),
        "link_errors": list(get_args(reasons.LinkErrorCode)),
        "ev_reasons": list(get_args(reasons.EvReason)),
        "cpi_reasons": list(get_args(reasons.CpiReason)),
        "request_errors": list(get_args(reasons.RequestErrorCode)),
        "flags": list(get_args(FlagCode)),
    }
    found = json.loads(FRONTEND_CODES.read_text(encoding="utf-8"))
    assert found == expected, (
        f"Update {FRONTEND_CODES.name} to:\n{json.dumps(expected, indent=2)}\n"
        "and add EN and AR text for each new code under pmo.codes (flags: pmo.flags)."
    )


def test_a_warning_lists_each_detail_once() -> None:
    report = ReportBuilder()
    report.warn("date_order_assumed", "Posting Date")
    report.warn("date_order_assumed", "Posting Date")
    report.warn("date_order_assumed", "Due Date")

    out = report.to_json()

    assert out["warnings"] == ["date_order_assumed"]
    assert out["warning_details"] == {"date_order_assumed": ["Posting Date", "Due Date"]}
