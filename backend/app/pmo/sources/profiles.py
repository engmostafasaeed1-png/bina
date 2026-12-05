"""Mapping profiles: which columns of a named export hold which canonical fields.

A profile is a YAML file in ``profiles/`` next to this module, validated by ``Profile`` and loaded
once. ``RECORD_FIELDS`` fixes the canonical fields of each record kind; a profile maps file
columns to them. Besides canonical fields a profile may declare *source-only helper* fields, and
only when something refers to them: ``line_identity.parts`` or another field's ``parts``. Helpers
(a posting row number, a fiscal year, a project code) exist to build an identity or a joined
value, and are never stored.
"""

import functools
from pathlib import Path
from typing import Any, Final, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

System = Literal["oracle_fusion", "sap_s4hana", "sap_b1", "aconex", "unifier", "escrow", "any"]
Record = Literal[
    "budget",
    "commitment",
    "actual_cost",
    "supplier_invoice",
    "customer_invoice",
    "receipt",
    "mixed_lines",
    "aconex_mail",
    "unifier_record",
    "any_line",
    "any_snapshot",
    "offplan_unit",
    "offplan_payment",
    "escrow_statement",
]
Status = Literal["draft", "verified"]
FieldType = Literal["text", "amount", "date", "enum"]
IdentityMode = Literal["key", "period", "key_or_period", "snapshot"]
# Which of day first and month first a date column is read in when every value fits both.
DateOrder = Literal["dmy", "mdy", "ymd"]

LINES: Final = (
    "line_id",
    "erp_project",
    "cost_element",
    "cost_element_name",
    "posting_date",
    "document_ref",
    "description",
    "party",
    "amount_project",
    "project_currency",
    "amount_txn",
    "txn_currency",
    "doc_type",
)
SNAPSHOTS: Final = (
    "erp_project",
    "cost_element",
    "cost_element_name",
    "erp_ref",
    "budget_version",
    "description",
    "party",
    "amount_project",
    "project_currency",
    "amount_txn",
    "txn_currency",
)
RECORD_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "actual_cost": LINES,
    "supplier_invoice": LINES,
    "customer_invoice": LINES,
    "receipt": LINES,
    "mixed_lines": LINES,
    "any_line": LINES,
    "budget": SNAPSHOTS,
    "commitment": SNAPSHOTS,
    "any_snapshot": SNAPSHOTS,
    "aconex_mail": (
        "mail_number",
        "mail_type",
        "subject",
        "from_user",
        "from_org",
        "to_users",
        "to_orgs",
        "cc",
        "sent_at",
        "response_required_by",
        "in_reply_to",
        "thread_ref",
        "status",
        "attachment_names",
    ),
    "unifier_record": (
        "record_number",
        "title",
        "status",
        "created_on",
        "due_on",
        "amount",
        "approved_amount",
        "currency",
        "cost_code",
        "references",
        "aconex_mail_ref",
    ),
    "offplan_unit": (
        "unit_ref",
        "wbs_code",
        "unit_type",
        "area_sqm",
        "price",
        "status",
        "sale_date",
        "buyer_ref",
    ),
    "offplan_payment": ("unit_ref", "paid_on", "amount", "kind", "reference"),
    # ``amount`` is the signed amount; ``amount_in`` and ``amount_out`` are the two columns of
    # a statement that has one for each direction (amount = in - out).
    "escrow_statement": (
        "posted_on",
        "description",
        "amount_in",
        "amount_out",
        "amount",
        "balance",
    ),
}
# Canonical fields a profile must map, and mark required.
REQUIRED_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    **{r: ("cost_element", "posting_date") for r in RECORD_FIELDS if RECORD_FIELDS[r] is LINES},
    "mixed_lines": ("cost_element", "posting_date", "doc_type"),
    **{r: ("cost_element",) for r in RECORD_FIELDS if RECORD_FIELDS[r] is SNAPSHOTS},
    "aconex_mail": ("mail_number",),
    "unifier_record": ("record_number",),
    "offplan_unit": ("unit_ref", "price"),
    "offplan_payment": ("unit_ref", "paid_on", "amount"),
    "escrow_statement": ("posted_on",),
}
LINE_RECORDS: Final = frozenset(r for r, f in RECORD_FIELDS.items() if f is LINES)
SNAPSHOT_RECORDS: Final = frozenset(r for r, f in RECORD_FIELDS.items() if f is SNAPSHOTS)

_AMOUNT_FIELDS: Final = frozenset(
    {
        "amount_project",
        "amount_txn",
        "amount",
        "approved_amount",
        "price",
        "area_sqm",
        "amount_in",
        "amount_out",
        "balance",
    }
)
_DATE_FIELDS: Final = frozenset(
    {
        "posting_date",
        "sent_at",
        "response_required_by",
        "created_on",
        "due_on",
        "sale_date",
        "paid_on",
        "posted_on",
    }
)
# The values an enum field may take. A profile's own maps and a tenant's value maps must land in
# these sets: downstream code (and database constraints) know no other values.
ENUM_VALUES: Final[dict[str, frozenset[str]]] = {
    "mail_type": frozenset(
        {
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
    ),
    "status": frozenset({"available", "reserved", "sold", "cancelled"}),  # offplan_unit
    "kind": frozenset({"reservation", "instalment", "refund"}),  # offplan_payment
    "doc_type": frozenset(
        {
            "actual_cost",
            "supplier_invoice",
            "customer_invoice",
            "receipt",
            "supplier_credit",
            "customer_credit",
        }
    ),
}
# Document types that reverse an earlier document: their amounts are stored negative, so sums
# over a project net the credit off the invoice it reverses.
CREDIT_DOC_TYPES: Final = frozenset({"supplier_credit", "customer_credit"})

# The only field whose unknown value skips the row instead of becoming ``other``.
_SKIPPABLE_ENUMS: Final = frozenset({"doc_type"})

PROFILES_DIR: Final = Path(__file__).with_name("profiles")


class FieldSpec(BaseModel):
    """One field: read from a column (``header`` aliases) or joined from ``parts``."""

    model_config = ConfigDict(extra="forbid")

    header: list[str] = Field(default_factory=list)
    required: bool = False
    type: Literal["text", "amount", "date"] | None = None
    parts: list[str] | None = None
    join: str = ""
    on_unknown: Literal["other", "skip"] = "other"

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if self.parts is None:
            if not self.header or not all(h.strip() for h in self.header):
                raise ValueError("a field needs header aliases or parts")
            if self.join:
                raise ValueError("join belongs with parts")
        else:
            if self.header:
                raise ValueError("a field has either header aliases or parts, not both")
            if not self.parts:
                raise ValueError("parts must not be empty")
        return self


class LineIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: IdentityMode
    parts: list[str] = Field(default_factory=list)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    system: System
    record: Record
    status: Status
    source_report: str
    line_identity: LineIdentity | None = None
    decimal: Literal[".", ","] = "."
    date_formats: list[str] = Field(default_factory=list)
    date_order: DateOrder
    fields: dict[str, FieldSpec]
    value_maps: dict[str, dict[str, str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        canonical = RECORD_FIELDS[self.record]
        _check_identity(self)
        referenced = set(self.line_identity.parts if self.line_identity else [])
        for name, spec in self.fields.items():
            if spec.parts is not None:
                if name not in canonical:
                    raise ValueError(f"{name}: a joined field must be a canonical field")
                for part in spec.parts:
                    target = self.fields.get(part)
                    if target is None or target.parts is not None:
                        raise ValueError(f"{name}: part {part} is not a field read from a column")
                    referenced.add(part)
        for part in referenced:
            if part not in self.fields:
                raise ValueError(f"line_identity part {part} is not a field of the profile")
        for name in self.fields:
            if name not in canonical and name not in referenced:
                raise ValueError(
                    f"{name} is not a field of {self.record} and nothing refers to it as a part"
                )
        for name in REQUIRED_FIELDS[self.record]:
            declared = self.fields.get(name)
            if declared is None or not declared.required:
                raise ValueError(f"{name} must be in the profile and required")
        for name, mapping in self.value_maps.items():
            if name not in self.fields or name not in canonical:
                raise ValueError(f"value_maps: {name} is not a canonical field of the profile")
            if not mapping or not all(k.strip() and v.strip() for k, v in mapping.items()):
                raise ValueError(f"value_maps: {name} has an empty value")
            allowed = ENUM_VALUES.get(name)
            if allowed is None or not set(mapping.values()) <= allowed:
                raise ValueError(f"value_maps: {name} maps to a value that is not allowed")
        for name, spec in self.fields.items():
            if spec.on_unknown == "skip" and name not in _SKIPPABLE_ENUMS:
                raise ValueError(f"{name}: only doc_type can skip an unknown value")
            if spec.type is not None and name in self.value_maps:
                raise ValueError(f"{name}: an enum field has no type")
        for fmt in self.date_formats:
            if "%" not in fmt:
                raise ValueError(f"date format {fmt!r} has no directive")
        return self

    def field_type(self, name: str) -> FieldType:
        spec = self.fields[name]
        if name in self.value_maps:
            return "enum"
        if spec.type is not None:
            return spec.type
        if name in _AMOUNT_FIELDS:
            return "amount"
        if name in _DATE_FIELDS:
            return "date"
        return "text"

    def mappable(self) -> dict[str, FieldSpec]:
        """The fields read from a column: what the column mapping assigns."""
        return {n: s for n, s in self.fields.items() if s.parts is None}

    def known_headers(self) -> set[str]:
        return {h for s in self.fields.values() for h in s.header}

    def stored_fields(self) -> list[str]:
        """The canonical fields of the record that this profile fills."""
        canonical = RECORD_FIELDS[self.record]
        return [n for n in self.fields if n in canonical]


def _check_identity(profile: Profile) -> None:
    identity = profile.line_identity
    if profile.record in LINE_RECORDS:
        allowed: tuple[str, ...] = ("key", "period", "key_or_period")
    elif profile.record in SNAPSHOT_RECORDS:
        allowed = ("snapshot",)
    else:
        if identity is not None:
            raise ValueError(f"{profile.record} has no line_identity")
        return
    if identity is None or identity.mode not in allowed:
        raise ValueError(f"{profile.record} needs a line_identity with mode in {allowed}")
    needs_parts = identity.mode in ("key", "key_or_period")
    if needs_parts != bool(identity.parts):
        raise ValueError(f"line_identity mode {identity.mode} and its parts do not fit")
    if identity.mode == "key_or_period" and len(identity.parts) != 1:
        raise ValueError("key_or_period takes exactly one identity part")
    if identity.mode == "key":
        # A line_id must not depend on which optional columns a tenant mapped, so every part of
        # a key is required: a row without one is skipped, never given a different id.
        for part in identity.parts:
            declared = profile.fields.get(part)
            if declared is not None and not declared.required:
                raise ValueError(f"line_identity part {part} must be required")


def parse_profile(text: str) -> Profile:
    data: Any = yaml.safe_load(text)
    return Profile.model_validate(data)


@functools.cache
def load_profiles() -> dict[str, Profile]:
    """Every built-in profile by key; the YAML files are read once."""
    profiles: dict[str, Profile] = {}
    for path in sorted(PROFILES_DIR.glob("*.yaml")):
        profile = parse_profile(path.read_text(encoding="utf-8"))
        if profile.key != path.stem:
            raise ValueError(f"{path.name}: key {profile.key} does not match the file name")
        profiles[profile.key] = profile
    return profiles


def get_profile(key: str) -> Profile | None:
    return load_profiles().get(key)
