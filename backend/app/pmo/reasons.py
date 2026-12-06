"""Every reason, error, warning and request code of the PMO imports, with its English sentence.

No other module adds a code without adding it here. A report's skip reasons are ``ReasonCode``,
an import's ``error_code`` is an ``ImportErrorCode`` (or a licence code written by the worker),
``warnings`` are ``WarningCode``, the link proposal job warns with ``LinkWarningCode`` (or
fails with ``LinkErrorCode``), earned
value says why it is not shown with ``EvReason`` or ``CpiReason``, and a refused request
answers ``{"detail", "code"}`` with a ``RequestErrorCode`` or an ``ImportErrorCode``. The
screens show these in words in English and Arabic; ``MESSAGES`` is the English text the API
sends in ``detail``.
"""

from typing import Any, Final, Literal

ReasonCode = Literal[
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
]

ImportErrorCode = Literal[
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
]

WarningCode = Literal[
    "decoded_cp1256",
    "data_date_from_next_data_date",
    "data_date_option_ignored",
    "own_organisation_not_set",
    "no_erp_project_filter",
    "empty_snapshot",
    "period_ignored",
    "date_order_assumed",
]

# Warnings of the link proposal job, shown on the Links screen (``proposal_state``).
LinkWarningCode = Literal["ai_budget_reached"]
# Why the link proposal job's AI step could not run at all for this company (the gateway's
# unavailable codes, and the router's set-up codes): the job ends failed at once, with no retries.
LinkErrorCode = Literal[
    "no_ai_key", "ai_off", "spend_cap_reached", "provider_off", "provider_not_passed"
]

# Why earned value is not shown (``EvReason``), or why its CPI is not (``CpiReason``).
EvReason = Literal["no_schedule", "no_links", "no_budget", "no_baseline", "no_counted_elements"]
CpiReason = Literal["no_actuals"]

# Codes of requests the API refuses before any import exists.
RequestErrorCode = Literal[
    "invalid_currency",
    "invalid_erp_system",
    "invalid_source_kind",
    "invalid_option",
    "missing_file",
    "project_not_found",
    "import_not_found",
    "invalid_mapping",
    "import_not_awaiting_mapping",
    "update_not_found",
    "no_schedule_update",
    "mail_not_found",
    "record_not_found",
    "bp_type_required",
    "cost_element_not_found",
    "invalid_link",
    "reject_reason_required",
]

MESSAGES: Final[dict[str, str]] = {
    # report reasons: why a row or entry was skipped
    "missing_required": "A required value is missing.",
    "bad_date": "A date could not be read.",
    "bad_amount": "An amount could not be read.",
    "duplicate_in_file": "The same record appears more than once in the file.",
    "other_project": "The record belongs to another project.",
    "outside_period": "The record falls outside the period of the file.",
    "no_line_id": "The line has no identifier, so it cannot be told apart from other lines.",
    "unknown_activity": "The activity is not in this schedule update.",
    "unknown_wbs": "The WBS element is not in this schedule update.",
    "not_pdf": "The attachment is not a PDF file.",
    "attachment_too_large": "The attachment is larger than 32 MB.",
    "attachment_too_many_pages": "The attachment has more than 600 pages.",
    "attachment_encrypted": "The attachment is password protected.",
    "attachment_unmatched": "The attachment matches no row of the register.",
    "unmapped_doc_type": "The document type is not mapped.",
    "cell_too_long": "A cell is longer than the 32,767 characters a spreadsheet cell can hold.",
    "unknown_unit": "The unit is not in the unit list of this escrow account.",
    "unmapped_value": "A status or payment type in the row is not mapped.",
    # import errors: why the whole import failed
    "already_imported": "This file was already imported into this project.",
    "wrong_file_type": "This file type is not accepted for this kind of import.",
    "too_large": "The file is larger than the 512 MB limit.",
    "pmo_settings_incomplete": "Complete the project's PMO settings before importing this file.",
    "profile_wrong_system": "The file does not look like an export from the chosen system.",
    "choose_p6_project": "The file holds several P6 projects. Choose the one to import.",
    "p6_project_mismatch": "The file is from a different P6 project than the earlier updates.",
    "no_data_date": "The file has no data date. Enter the data date to import it.",
    "data_date_exists": "A schedule update with this data date was already imported.",
    "unexpected_table_order": "The tables of the file are in an order Project 3D AI cannot read.",
    "period_overlaps": "The period of the file overlaps a period that was already imported.",
    "period_required": "Enter the period that this file covers.",
    "mode_conflict": (
        "Lines of this kind were imported before with line ids in one way and by period in the "
        "other. Import them the same way as before."
    ),
    "not_tabular": "The file is not a table Project 3D AI can read.",
    "no_header": "No header row was found in the file.",
    "link_exists": "This link already exists.",
    "internal_error": "The import failed because of an error in Project 3D AI. Try again later.",
    "interrupted": "The import was interrupted before it finished. Upload the file again.",
    "escrow_not_set_up": (
        "Set up the project's escrow account before importing units, payments or statements."
    ),
    "mapping_expired": (
        "The columns were not confirmed within 7 days, so the file was deleted. Upload it again."
    ),
    "undone": "This import was undone: the rows it loaded were removed.",
    # warnings: the import finished, but check this
    "decoded_cp1256": "The file was not in UTF-8 and was read as Windows-1256 (Arabic).",
    "data_date_from_next_data_date": "The data date was taken from the next data date.",
    "data_date_option_ignored": "The data date you entered was ignored: the file has its own.",
    "own_organisation_not_set": "Your organisation name is not set in the PMO settings.",
    "no_erp_project_filter": (
        "No ERP project reference is set, so every project in the file was read."
    ),
    "empty_snapshot": "No row of the file was imported, so the earlier snapshot stays current.",
    "period_ignored": "The lines have ids, so the period you entered was ignored.",
    "date_order_assumed": (
        "Every date in a column could be read day first or month first, so the usual date "
        "order of this export type was used. Check the dates, or import again with the date "
        "order you need."
    ),
    # link proposal warnings: the job finished, but check this
    "ai_budget_reached": (
        "AI suggestions stopped at the limit for this run. Ask for proposals again to continue."
    ),
    # link proposal errors: the AI step could not run for this company; rule proposals stand
    "no_ai_key": "AI is not set up for this company. Rule-based proposals are shown.",
    "ai_off": "AI is switched off for this company. Rule-based proposals are shown.",
    "spend_cap_reached": "This month's AI spend limit is reached. Rule-based proposals are shown.",
    "provider_off": (
        "The AI service for link suggestions is switched off. Rule-based proposals are shown."
    ),
    "provider_not_passed": (
        "The AI service for link suggestions is not cleared for use yet. "
        "Rule-based proposals are shown."
    ),
    # earned value not shown, or its CPI not shown
    "no_schedule": "No P6 update imported yet.",
    "no_links": "No P6 activities are linked to cost elements yet.",
    "no_baseline": "Flag a baseline update to compute planned value.",
    "no_budget": "Linked cost elements have no budget or cost-loaded figure.",
    "no_counted_elements": (
        "No cost element has both a budget and a linked baseline activity, so earned value "
        "cannot be worked out."
    ),
    "no_actuals": "No actual cost up to the data date.",
    # requests refused before an import exists
    "invalid_currency": "The currency must be three capital letters, such as SAR.",
    "invalid_erp_system": "The ERP system must be oracle_fusion, sap_s4hana or sap_b1.",
    "invalid_source_kind": "The kind of import is not one Project 3D AI knows.",
    "invalid_option": "An import option has a value Bina cannot read.",
    "missing_file": "Attach the file to import.",
    "project_not_found": "Project not found.",
    "import_not_found": "Import not found.",
    "invalid_mapping": "The column mapping names a field or value map the profile does not have.",
    "import_not_awaiting_mapping": "This import is not waiting for a column mapping.",
    "update_not_found": "Schedule update not found.",
    "no_schedule_update": "This project has no schedule update yet.",
    "mail_not_found": "Mail not found.",
    "record_not_found": "Change record not found.",
    "bp_type_required": "Enter the business process type of the records, such as Change Order.",
    "cost_element_not_found": "Cost element not found.",
    "invalid_link": "Give exactly the two records this kind of link joins.",
    "reject_reason_required": "Enter why the link is rejected, in at most 500 characters.",
}


class PmoError(Exception):
    """A refused PMO request. The API answers ``status`` with ``{"detail", "code", **extra}``."""

    def __init__(
        self,
        status: int,
        code: ImportErrorCode | RequestErrorCode | ReasonCode,
        detail: str | None = None,
        **extra: Any,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail or MESSAGES[code]
        self.extra = extra

    def body(self) -> dict[str, Any]:
        return {"detail": self.detail, "code": self.code, **self.extra}
