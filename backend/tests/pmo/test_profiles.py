"""Mapping profiles: the built-in YAML files, their validation, proposals and row mapping."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.pmo.report import ReportBuilder
from app.pmo.sources.mapping import (
    SavedMapping,
    map_row,
    merged_value_maps,
    propose,
)
from app.pmo.sources.profiles import (
    ENUM_VALUES,
    RECORD_FIELDS,
    Profile,
    get_profile,
    load_profiles,
)

BUILT_IN = {
    "aconex_mail_register",
    "unifier_bp",
    "fusion_budgets",
    "fusion_commitments",
    "fusion_actuals",
    "fusion_billing",
    "sap_cji3_actuals",
    "sap_cji5_commitments",
    "sap_budget",
    "b1_project_lines",
    "b1_project_budget",
    "b1_project_commitments",
    "generic_lines",
    "generic_snapshot",
    "escrow_units",
    "escrow_payments",
    "escrow_statement",
}


def base() -> dict[str, Any]:
    """A valid snapshot profile to bend in each rejection test."""
    return {
        "key": "t",
        "system": "any",
        "record": "any_snapshot",
        "status": "draft",
        "source_report": "test",
        "line_identity": {"mode": "snapshot", "parts": []},
        "decimal": ".",
        "date_formats": ["%Y-%m-%d"],
        "date_order": "ymd",
        "fields": {
            "cost_element": {"header": ["Cost Element"], "required": True},
            "amount_project": {"header": ["Amount"], "type": "amount"},
        },
    }


def test_every_builtin_profile_loads_and_is_draft() -> None:
    profiles = load_profiles()
    assert set(profiles) == BUILT_IN
    for key, profile in profiles.items():
        assert profile.key == key
        assert profile.status == "draft"
        assert profile.source_report
        assert profile.known_headers()
        assert profile.record in RECORD_FIELDS
    assert get_profile("sap_cji3_actuals") is profiles["sap_cji3_actuals"]  # loaded once
    assert get_profile("nope") is None


def test_every_builtin_profile_declares_its_date_order() -> None:
    orders = {key: p.date_order for key, p in load_profiles().items()}
    month_first = {"fusion_actuals", "fusion_billing", "fusion_budgets", "fusion_commitments"}
    month_first.add("unifier_bp")
    assert {k for k, o in orders.items() if o == "mdy"} == month_first
    assert {k for k, o in orders.items() if o != "mdy"} == BUILT_IN - month_first
    assert set(orders.values()) == {"dmy", "mdy"}


def test_a_profile_without_a_date_order_is_refused() -> None:
    raw = base()
    del raw["date_order"]
    with pytest.raises(ValidationError):
        Profile.model_validate(raw)
    raw["date_order"] = "dym"
    with pytest.raises(ValidationError):
        Profile.model_validate(raw)


def test_builtin_contents_follow_the_brief() -> None:
    p = get_profile
    cji3 = p("sap_cji3_actuals")
    assert cji3 is not None
    assert (cji3.system, cji3.record, cji3.decimal) == ("sap_s4hana", "actual_cost", ",")
    assert cji3.line_identity is not None
    assert cji3.line_identity.mode == "key"
    assert cji3.line_identity.parts == ["document_number", "posting_row", "fiscal_year"]
    fusion = p("fusion_actuals")
    assert fusion is not None and fusion.line_identity is not None
    assert (fusion.line_identity.mode, fusion.line_identity.parts) == ("key", ["line_id"])
    assert fusion.fields["line_id"].header[0] == "Expenditure Item ID"
    billing = p("fusion_billing")
    assert billing is not None and billing.record == "customer_invoice"
    assert billing.fields["line_id"].header[0] == "Invoice Line ID"
    b1 = p("b1_project_lines")
    assert b1 is not None and b1.line_identity is not None
    assert (b1.record, b1.line_identity.mode) == ("mixed_lines", "period")
    assert b1.fields["cost_element"].parts == ["project_code", "phase"]
    assert b1.value_maps["doc_type"] == {
        "OPCH": "supplier_invoice",
        "OINV": "customer_invoice",
        "ORCT": "receipt",
        "OJDT": "actual_cost",
        "18": "supplier_invoice",  # numeric Object Type codes
        "13": "customer_invoice",
        "24": "receipt",
        "30": "actual_cost",
        "ORPC": "supplier_credit",  # credit memos reverse their invoice
        "ORIN": "customer_credit",
        "19": "supplier_credit",
        "14": "customer_credit",
    }
    assert p("generic_lines").record == "any_line"  # type: ignore[union-attr]
    assert p("generic_lines").line_identity.mode == "key_or_period"  # type: ignore[union-attr]
    assert p("generic_snapshot").record == "any_snapshot"  # type: ignore[union-attr]
    for key in ("fusion_budgets", "fusion_commitments", "sap_budget", "b1_project_budget"):
        assert RECORD_FIELDS[p(key).record] == RECORD_FIELDS["any_snapshot"]  # type: ignore[union-attr]
    aconex = p("aconex_mail_register")
    assert aconex is not None
    assert set(aconex.value_maps["mail_type"].values()) == {
        "letter",
        "instruction",
        "site_instruction",
        "rfi",
        "rfi_response",
        "notice",
        "transmittal",
        "submittal",
        "minutes",
        "other",
    }
    assert aconex.line_identity is None
    assert all(set(m.values()) <= ENUM_VALUES[f] for f, m in aconex.value_maps.items())
    unifier = p("unifier_bp")
    assert unifier is not None and unifier.record == "unifier_record"
    assert "status" not in unifier.value_maps  # Unifier statuses are free text


def test_valid_profile_dict_loads() -> None:
    assert Profile.model_validate(base()).key == "t"


def test_profile_with_unknown_field_rejected() -> None:
    raw = base()
    raw["fields"]["colour"] = {"header": ["Colour"]}
    with pytest.raises(ValidationError, match="colour"):
        Profile.model_validate(raw)


def test_helper_field_allowed_only_when_referenced() -> None:
    raw = base()
    raw["record"] = "any_line"
    raw["line_identity"] = {"mode": "key", "parts": ["document_number", "posting_row"]}
    raw["fields"] = {
        "cost_element": {"header": ["WBS"], "required": True},
        "posting_date": {"header": ["Date"], "required": True},
        "document_number": {"header": ["Doc"], "required": True},
        "posting_row": {"header": ["Row"], "required": True},
    }
    assert Profile.model_validate(raw).fields["posting_row"].required

    unreferenced = {**raw, "line_identity": {"mode": "key", "parts": ["document_number"]}}
    with pytest.raises(ValidationError, match="posting_row"):
        Profile.model_validate(unreferenced)

    via_parts = base()
    via_parts["fields"]["description"] = {"parts": ["ref_a", "ref_b"], "join": "/"}
    via_parts["fields"]["ref_a"] = {"header": ["A"]}
    via_parts["fields"]["ref_b"] = {"header": ["B"]}
    assert Profile.model_validate(via_parts).fields["description"].join == "/"


def test_profile_missing_required_canonical_field_rejected() -> None:
    raw = base()
    del raw["fields"]["cost_element"]
    with pytest.raises(ValidationError, match="cost_element"):
        Profile.model_validate(raw)
    raw = base()
    raw["fields"]["cost_element"]["required"] = False
    with pytest.raises(ValidationError, match="cost_element"):
        Profile.model_validate(raw)


@pytest.mark.parametrize(
    "bend",
    [
        lambda r: r.update(status="final"),
        lambda r: r.update(system="sap_ecc"),
        lambda r: r.update(record="whatever"),
        lambda r: r.update(decimal=";"),
        lambda r: r.update(unexpected=1),
        lambda r: r["fields"]["amount_project"].update(type="money"),
        lambda r: r["fields"]["amount_project"].update(header=[]),
        lambda r: r["fields"]["amount_project"].update(parts=["cost_element"]),
        lambda r: r.update(value_maps={"party": {"A": "b"}}),  # party is not an enum field here
        lambda r: r["line_identity"].update(mode="key"),  # key mode needs parts
        lambda r: r.update(line_identity=None),  # a snapshot record needs an identity mode
    ],
)
def test_profile_rejections(bend: Any) -> None:
    raw = base()
    bend(raw)
    with pytest.raises(ValidationError):
        Profile.model_validate(raw)


def test_record_field_lists() -> None:
    assert RECORD_FIELDS["actual_cost"][:3] == ("line_id", "erp_project", "cost_element")
    assert "budget_version" in RECORD_FIELDS["budget"]
    assert RECORD_FIELDS["aconex_mail"][0] == "mail_number"
    assert RECORD_FIELDS["unifier_record"][-1] == "aconex_mail_ref"


def test_propose_uses_aliases_then_saved_mapping() -> None:
    profile = get_profile("sap_cji3_actuals")
    assert profile is not None
    headers = ["Document Number", "WBS Element", "Posting Row", "Mystery", "Amt (renamed)"]

    by_alias = propose(profile, headers, None)
    assert by_alias.profile_key == "sap_cji3_actuals"
    assert by_alias.headers == headers
    assert by_alias.mapping["document_number"] == "Document Number"
    assert by_alias.mapping["cost_element"] == "WBS Element"
    assert by_alias.mapping["amount_project"] is None
    assert "posting_date" in by_alias.missing_required  # no alias in this file
    assert "amount_project" not in by_alias.missing_required  # not required

    saved = SavedMapping(
        profile_key="sap_cji3_actuals",
        mapping={
            "amount_project": "Amt (renamed)",
            "posting_date": "Gone",
            "cost_element": "Mystery",
        },
        value_maps={},
    )
    remembered = propose(profile, headers, saved)
    assert remembered.mapping["amount_project"] == "Amt (renamed)"  # the saved header wins
    assert remembered.mapping["cost_element"] == "Mystery"  # even over an alias that exists
    assert remembered.mapping["posting_date"] is None  # its saved header is not in the file
    assert remembered.mapping["document_number"] == "Document Number"  # aliases fill the rest


def test_propose_matches_headers_normalised_and_gives_five_string_samples() -> None:
    profile = get_profile("generic_snapshot")
    assert profile is not None
    p = propose(
        profile,
        ["cost ELEMENT", "Amount"],
        None,
        sample_rows=[{"cost ELEMENT": "A", "Amount": Decimal("1.5")}] * 7,
    )
    assert p.mapping["cost_element"] == "cost ELEMENT"
    assert p.missing_required == []
    assert len(p.sample_rows) == 5
    assert p.sample_rows[0] == {"cost ELEMENT": "A", "Amount": "1.5"}


def cji3_mapping() -> dict[str, str | None]:
    profile = get_profile("sap_cji3_actuals")
    assert profile is not None
    p = propose(
        profile,
        [
            "Document Number",
            "Posting Row",
            "Fiscal Year",
            "WBS Element",
            "Posting Date",
            "Value in Obj. Crcy",
            "Name",
        ],
        None,
    )
    return p.mapping


def test_map_row_reads_sap_text_formats_and_builds_line_id() -> None:
    profile = get_profile("sap_cji3_actuals")
    assert profile is not None
    report = ReportBuilder()
    row: dict[str, Any] = {
        "Document Number": Decimal("4500012345"),
        "Posting Row": "2",
        "Fiscal Year": "2027",
        "WBS Element": "P1.1",
        "Posting Date": "03.02.2027",
        "Value in Obj. Crcy": "1.234,56-",
        "Name": "  Steel ",
    }
    out = map_row(profile, cji3_mapping(), merged_value_maps(profile, None), row, report, 9)
    assert out is not None
    assert out["line_id"] == "4500012345|2|2027"
    assert out["cost_element"] == "P1.1"
    assert out["posting_date"] == date(2027, 2, 3)
    assert out["amount_project"] == Decimal("-1234.56")
    assert "document_number" not in out  # source-only helpers are never stored
    assert "posting_row" not in out and "fiscal_year" not in out
    assert report.to_json()["counts"]["skipped"] == 0


def test_blank_identity_part_skips_the_row_instead_of_changing_the_id() -> None:
    profile = get_profile("sap_cji3_actuals")
    assert profile is not None
    row: dict[str, Any] = {
        "Document Number": "4500",
        "Posting Row": "1",
        "Fiscal Year": None,
        "WBS Element": "P1",
        "Posting Date": "03.02.2027",
    }
    report = ReportBuilder()
    assert map_row(profile, cji3_mapping(), {}, row, report, 2) is None
    assert report.to_json()["skipped_rows"] == [
        {"row": 2, "code": "missing_required", "detail": "fiscal_year"}
    ]


def test_line_id_does_not_depend_on_which_columns_are_mapped() -> None:
    """Every identity part of a key is required, so the same line has one id or is skipped."""
    for key in ("sap_cji3_actuals", "fusion_actuals", "fusion_billing"):
        profile = get_profile(key)
        assert profile is not None and profile.line_identity is not None
        assert profile.line_identity.mode == "key"
        assert all(profile.fields[p].required for p in profile.line_identity.parts)
    profile = get_profile("sap_cji3_actuals")
    assert profile is not None
    without_year = propose(
        profile, ["Document Number", "Posting Row", "WBS Element", "Posting Date"], None
    )
    assert "fiscal_year" in without_year.missing_required  # asked for, never silently dropped


def test_key_mode_with_an_optional_part_is_rejected() -> None:
    raw = base()
    raw["record"] = "any_line"
    raw["line_identity"] = {"mode": "key", "parts": ["document_number"]}
    raw["fields"] = {
        "cost_element": {"header": ["WBS"], "required": True},
        "posting_date": {"header": ["Date"], "required": True},
        "document_number": {"header": ["Doc"]},
    }
    with pytest.raises(ValidationError, match="document_number"):
        Profile.model_validate(raw)
    raw["line_identity"] = {"mode": "key_or_period", "parts": ["document_number", "cost_element"]}
    with pytest.raises(ValidationError, match="exactly one"):
        Profile.model_validate(raw)


def test_line_id_parts_keep_their_slots_and_escape_the_separator() -> None:
    raw = base()
    raw["record"] = "any_line"
    raw["line_identity"] = {"mode": "key", "parts": ["part_a", "part_b"]}
    raw["fields"] = {
        "cost_element": {"header": ["WBS"], "required": True},
        "posting_date": {"header": ["Date"], "required": True},
        "part_a": {"header": ["A"], "required": True},
        "part_b": {"header": ["B"], "required": True},
    }
    profile = Profile.model_validate(raw)
    mapping = propose(profile, ["WBS", "Date", "A", "B"], None).mapping

    def line_id(a: str, b: str) -> str:
        row: dict[str, Any] = {"WBS": "x", "Date": "2027-02-03", "A": a, "B": b}
        out = map_row(profile, mapping, {}, row, ReportBuilder(), 2)
        assert out is not None
        return str(out["line_id"])

    assert line_id("a|b", "c") != line_id("a", "b|c")
    assert line_id("a", "b") == "a|b"
    assert line_id("a" + chr(92), "b") != line_id("a", chr(92) + "b")


@pytest.mark.parametrize(
    ("change", "code", "field"),
    [
        ({"WBS Element": None}, "missing_required", "cost_element"),
        ({"WBS Element": "  "}, "missing_required", "cost_element"),
        ({"Document Number": None}, "missing_required", "document_number"),
        ({"Value in Obj. Crcy": "abc"}, "bad_amount", "amount_project"),
        ({"Posting Date": "99.99.2027"}, "bad_date", "posting_date"),
        ({"Posting Date": None}, "missing_required", "posting_date"),
    ],
)
def test_map_row_skips_with_a_reason(change: dict[str, Any], code: str, field: str) -> None:
    profile = get_profile("sap_cji3_actuals")
    assert profile is not None
    row: dict[str, Any] = {
        "Document Number": "4500",
        "Posting Row": "1",
        "Fiscal Year": "2027",
        "WBS Element": "P1",
        "Posting Date": "03.02.2027",
        "Value in Obj. Crcy": "10,00",
    }
    row.update(change)
    report = ReportBuilder()
    assert map_row(profile, cji3_mapping(), {}, row, report, 14) is None
    out = report.to_json()
    assert out["counts"]["skipped"] == 1
    assert out["skipped_rows"] == [{"row": 14, "code": code, "detail": field}]


def test_map_row_joins_parts_and_skips_an_unmapped_doc_type() -> None:
    profile = get_profile("b1_project_lines")
    assert profile is not None
    headers = [h for f in profile.fields.values() for h in f.header[:1]]
    mapping = propose(profile, headers, None).mapping
    assert mapping["doc_type"] is not None
    report = ReportBuilder()
    maps = merged_value_maps(profile, None)

    def row(doc_type: str) -> dict[str, Any]:
        out: dict[str, Any] = {h: None for h in headers}
        out[str(mapping["project_code"])] = "PRJ1"
        out[str(mapping["phase"])] = "Civil"
        out[str(mapping["posting_date"])] = date(2027, 2, 3)
        out[str(mapping["doc_type"])] = doc_type
        return out

    good = map_row(profile, mapping, maps, row("OPCH"), report, 5)
    assert good is not None
    assert good["cost_element"] == "PRJ1/Civil"
    assert good["doc_type"] == "supplier_invoice"
    assert good.get("line_id") is None  # period mode: no key
    assert map_row(profile, mapping, maps, row("ZZZZ"), report, 6) is None
    out = report.to_json()
    assert out["skipped_rows"] == [{"row": 6, "code": "unmapped_doc_type", "detail": "doc_type"}]
    assert out["unmapped"] == [{"field": "doc_type", "value": "ZZZZ", "count": 1}]


def test_unknown_value_counted_unmapped_and_mapped_to_other() -> None:
    profile = get_profile("aconex_mail_register")
    assert profile is not None
    headers = [f.header[0] for f in profile.fields.values() if f.header]
    mapping = propose(profile, headers, None).mapping
    report = ReportBuilder()
    maps = merged_value_maps(profile, None)

    def row(mail_type: str) -> dict[str, Any]:
        out: dict[str, Any] = {h: None for h in headers}
        out[str(mapping["mail_number"])] = "ABC-LTR-001"
        out[str(mapping["mail_type"])] = mail_type
        return out

    assert map_row(profile, mapping, maps, row("Site Instruction"), report, 2) == {
        **{k: None for k in RECORD_FIELDS["aconex_mail"]},
        "mail_number": "ABC-LTR-001",
        "mail_type": "site_instruction",
    }
    odd = map_row(profile, mapping, maps, row("Pigeon Post"), report, 3)
    assert odd is not None and odd["mail_type"] == "other"
    odd2 = map_row(profile, mapping, maps, row("Pigeon Post"), report, 4)
    assert odd2 is not None
    out = report.to_json()
    assert out["counts"]["unmapped"] == 2  # rows 3 and 4; the mapped row 2 does not count
    assert out["unmapped"] == [{"field": "mail_type", "value": "Pigeon Post", "count": 2}]
    assert out["counts"]["skipped"] == 0


def test_saved_value_maps_overlay_the_profile_and_normalise_case() -> None:
    profile = get_profile("aconex_mail_register")
    assert profile is not None
    saved = SavedMapping("aconex_mail_register", {}, {"mail_type": {"Pigeon Post": "letter"}})
    maps = merged_value_maps(profile, saved)
    assert maps["mail_type"]["Pigeon Post"] == "letter"
    assert maps["mail_type"]["Site Instruction"] == "site_instruction"
    headers = [f.header[0] for f in profile.fields.values() if f.header]
    mapping = propose(profile, headers, None).mapping
    row: dict[str, Any] = {h: None for h in headers}
    row[str(mapping["mail_number"])] = "X"
    row[str(mapping["mail_type"])] = "  pigeon   POST "
    out = map_row(profile, mapping, maps, row, ReportBuilder(), 2)
    assert out is not None and out["mail_type"] == "letter"


def test_generic_lines_key_or_period() -> None:
    profile = get_profile("generic_lines")
    assert profile is not None
    headers = ["Line ID", "Cost Element", "Posting Date", "Amount"]
    mapping = propose(profile, headers, None).mapping
    with_key = map_row(
        profile,
        mapping,
        {},
        {"Line ID": "L1", "Cost Element": "A", "Posting Date": "2027-02-03", "Amount": "5"},
        ReportBuilder(),
        2,
    )
    assert with_key is not None and with_key["line_id"] == "L1"
    without = map_row(
        profile,
        mapping,
        {},
        {"Line ID": None, "Cost Element": "A", "Posting Date": "2027-02-03", "Amount": "5"},
        ReportBuilder(),
        3,
    )
    assert without is not None and without["line_id"] is None  # the loader treats it as period


def test_key_mode_without_an_identity_is_skipped_with_a_reason() -> None:
    profile = get_profile("fusion_actuals")
    assert profile is not None
    headers = [f.header[0] for f in profile.fields.values() if f.header]
    mapping = propose(profile, headers, None).mapping
    row: dict[str, Any] = {h: None for h in headers}
    row[str(mapping["cost_element"])] = "T1"
    row[str(mapping["posting_date"])] = "2027-02-03"
    report = ReportBuilder()
    assert map_row(profile, mapping, {}, row, report, 8) is None
    assert report.to_json()["skipped_rows"][0]["code"] == "missing_required"  # line_id is required


def test_profile_value_map_target_outside_the_enum_is_rejected() -> None:
    raw = base()
    raw["record"] = "aconex_mail"
    raw["line_identity"] = None
    raw["fields"] = {
        "mail_number": {"header": ["No"], "required": True},
        "mail_type": {"header": ["Type"]},
    }
    raw["value_maps"] = {"mail_type": {"Letter": "letter"}}
    Profile.model_validate(raw)
    raw["value_maps"] = {"mail_type": {"Letter": "banana"}}
    with pytest.raises(ValidationError, match="not allowed"):
        Profile.model_validate(raw)


def test_b1_numeric_object_type_codes_map_and_unlisted_ones_skip() -> None:
    profile = get_profile("b1_project_lines")
    assert profile is not None
    headers = [h for f in profile.fields.values() for h in f.header[:1]]
    mapping = propose(profile, headers, None).mapping
    maps = merged_value_maps(profile, None)
    report = ReportBuilder()

    def row(code: object) -> dict[str, Any]:
        out: dict[str, Any] = {h: None for h in headers}
        out[str(mapping["project_code"])] = "P"
        out[str(mapping["posting_date"])] = date(2027, 2, 3)
        out[str(mapping["doc_type"])] = code
        return out

    got = map_row(profile, mapping, maps, row(Decimal("18")), report, 2)
    assert got is not None and got["doc_type"] == "supplier_invoice"
    got = map_row(profile, mapping, maps, row("30"), report, 3)
    assert got is not None and got["doc_type"] == "actual_cost"
    assert map_row(profile, mapping, maps, row(Decimal("22")), report, 4) is None  # a PO
    assert report.to_json()["skipped_rows"][0]["code"] == "unmapped_doc_type"


def test_b1_credit_memo_nets_off_its_invoice() -> None:
    profile = get_profile("b1_project_lines")
    assert profile is not None
    headers = [h for f in profile.fields.values() for h in f.header[:1]]
    mapping = propose(profile, headers, None).mapping
    maps = merged_value_maps(profile, None)
    report = ReportBuilder()

    def line(code: str, amount: str, foreign: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {h: None for h in headers}
        out[str(mapping["project_code"])] = "P"
        out[str(mapping["posting_date"])] = date(2027, 2, 3)
        out[str(mapping["doc_type"])] = code
        out[str(mapping["amount_project"])] = amount
        out[str(mapping["amount_txn"])] = foreign
        return out

    rows = [
        map_row(profile, mapping, maps, line("18", "100.00", "26.67"), report, 2),
        map_row(profile, mapping, maps, line("19", "30.00", "8.00"), report, 3),  # positive total
        map_row(profile, mapping, maps, line("ORPC", "-5.00"), report, 4),  # exported negative
        map_row(profile, mapping, maps, line("14", "40.00"), report, 5),
        map_row(profile, mapping, maps, line("13", "200.00"), report, 6),
    ]
    assert all(r is not None for r in rows)
    kinds = [r["doc_type"] for r in rows if r]
    assert kinds == [
        "supplier_invoice",
        "supplier_credit",
        "supplier_credit",
        "customer_credit",
        "customer_invoice",
    ]
    supplier = sum(
        (r["amount_project"] for r in rows if r and r["doc_type"].startswith("supplier")),
        Decimal(0),
    )
    assert supplier == Decimal("65.00")  # 100 - 30 - 5
    customer = sum(
        (r["amount_project"] for r in rows if r and r["doc_type"].startswith("customer")),
        Decimal(0),
    )
    assert customer == Decimal("160.00")  # 200 - 40
    assert rows[1] is not None and rows[1]["amount_txn"] == Decimal("-8.00")
    assert rows[2] is not None and rows[2]["amount_project"] == Decimal("-5.00")  # not re-flipped
    assert rows[0] is not None and rows[0]["amount_txn"] == Decimal("26.67")
    assert report.to_json()["counts"]["skipped"] == 0


def test_invoice_100_and_credit_memo_30_net_to_70() -> None:
    profile = get_profile("b1_project_lines")
    assert profile is not None
    headers = [h for f in profile.fields.values() for h in f.header[:1]]
    mapping = propose(profile, headers, None).mapping
    maps = merged_value_maps(profile, None)
    total = Decimal(0)
    for number, (code, amount) in enumerate([("OPCH", "100"), ("ORPC", "30")], start=2):
        row: dict[str, Any] = {h: None for h in headers}
        row[str(mapping["project_code"])] = "P"
        row[str(mapping["posting_date"])] = date(2027, 2, 3)
        row[str(mapping["doc_type"])] = code
        row[str(mapping["amount_project"])] = amount
        out = map_row(profile, mapping, maps, row, ReportBuilder(), number)
        assert out is not None
        total += out["amount_project"]
    assert total == Decimal("70")


def test_b1_open_purchase_orders_fixture_reads_as_commitments() -> None:
    from pathlib import Path

    from app.pmo.sources.tabular import open_tabular

    profile = get_profile("b1_project_commitments")
    assert profile is not None
    assert (profile.status, profile.record, profile.system) == ("draft", "commitment", "sap_b1")
    path = Path(__file__).with_name("fixtures_b1_open_po.csv")
    report = ReportBuilder()
    with open_tabular(path, "csv", known_headers=profile.known_headers()) as tab:
        proposal = propose(profile, tab.headers, None)
        assert proposal.missing_required == []
        assert proposal.mapping["erp_ref"] == "PO Number"
        assert proposal.mapping["amount_project"] == "Open Amount (LC)"
        out = [
            map_row(profile, proposal.mapping, {}, row, report, number) for number, row in tab.rows
        ]
    assert [o["cost_element"] if o else None for o in out] == [
        "TWR/Civil",
        "TWR/Civil",
        "TWR",
        None,
    ]
    first = out[0]
    assert first is not None
    assert first["erp_ref"] == "4001"
    assert first["amount_project"] == Decimal("125000.50")
    assert first["party"] == "Al Noor Steel"
    assert first["txn_currency"] == "USD"
    assert report.to_json()["skipped_rows"] == [
        {"row": 5, "code": "missing_required", "detail": "project_code"}
    ]
