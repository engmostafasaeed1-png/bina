"""Request and answer shapes of the escrow API."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Pct = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=2)]
Money = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=4)]
Wbs = Annotated[str, Field(min_length=1, max_length=100)]
FileKind = Literal["certificate", "evidence"]


class AccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    regime: Literal["sa_wafi"] = "sa_wafi"
    licence_number: str = Field(min_length=1, max_length=100)
    licence_date: date | None = None
    bank_name: str = Field(min_length=1, max_length=200)
    # The last four digits only; a longer value (a full IBAN) is refused, never stored.
    account_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    currency: Literal["SAR"] = "SAR"
    sellable_value: Money | None = None
    scope_wbs: list[Wbs] = Field(default_factory=list, max_length=200)
    waiting_days: int = Field(default=30, ge=0, le=365)
    sales_ahead_points: Pct = Decimal(20)
    tolerance_pct: Pct = Decimal("0.5")
    tolerance_min: Money = Decimal(10000)


class AccountView(AccountIn):
    id: uuid.UUID


class StageIn(BaseModel):
    """One stage; its position is its place in the list. ``id`` names an existing stage."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=200)
    wbs_code: Wbs | None = None
    threshold_pct: Pct
    release_kind: Literal["cumulative_share", "fixed_amount"]
    release_share_pct: Pct | None = None
    release_amount: Money | None = None

    @model_validator(mode="after")
    def _one_release(self) -> Self:
        share = self.release_kind == "cumulative_share"
        if share != (self.release_share_pct is not None) or (not share) != (
            self.release_amount is not None
        ):
            raise ValueError("a share stage sets release_share_pct, an amount stage release_amount")
        return self


class StageView(BaseModel):
    id: uuid.UUID
    position: int
    name: str
    wbs_code: str | None
    threshold_pct: Decimal
    release_kind: str
    release_share_pct: Decimal | None
    release_amount: Decimal | None


class NodeView(BaseModel):
    wbs_code: str | None
    name: str
    expected_pct: Decimal | None  # None: not available (never 0%)
    activities: int


class ExpectedView(BaseModel):
    """Expected progress. With no account (or no schedule and no typed figure) ``source`` is
    ``none``, ``nodes`` is empty or unavailable and ``total.expected_pct`` is None."""

    source: Literal["schedule", "manual", "none"]
    update_id: uuid.UUID | None
    data_date: date | None
    total: NodeView
    nodes: list[NodeView]
    missing_codes: list[str]
    ambiguous_codes: list[str]


class CertificateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issued_on: date
    issued_by: str = Field(min_length=1, max_length=200)
    wbs_code: Wbs | None = None
    certified_pct: Pct
    file_id: uuid.UUID | None = None


class CertificateView(BaseModel):
    id: uuid.UUID
    issued_on: date
    issued_by: str
    wbs_code: str | None
    certified_pct: Decimal
    file_id: uuid.UUID | None
    created_at: datetime


class ManualProgressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date
    wbs_code: Wbs | None = None
    expected_pct: Pct


class FileView(BaseModel):
    id: uuid.UUID
    kind: FileKind
    filename: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime


class WarningView(BaseModel):
    """A warning on the escrow screen; ``figures`` are the numbers behind it, as strings."""

    code: str
    severity: Literal["info", "warn", "alert"]
    stage_id: uuid.UUID | None = None
    draw_id: uuid.UUID | None = None
    figures: dict[str, str] = Field(default_factory=dict)


class MonthPointView(BaseModel):
    month: str
    collected_share_pct: Decimal | None
    certified_pct: Decimal | None


class MoneyView(BaseModel):
    """Sold value, collected, released and balances of the account (SAR)."""

    sold_value: Decimal
    collected: Decimal
    released: Decimal
    expected_balance: Decimal
    bank_balance: Decimal | None
    bank_balance_on: date | None
    collected_share_pct: Decimal | None
    monthly: list[MonthPointView] = Field(default_factory=list)


class UnitView(BaseModel):
    id: uuid.UUID
    unit_ref: str
    wbs_code: str | None
    unit_type: str | None
    area_sqm: Decimal | None
    price: Decimal
    status: str
    sale_date: date | None
    buyer_ref: str | None


class PaymentView(BaseModel):
    id: uuid.UUID
    unit_ref: str
    paid_on: date
    amount: Decimal
    kind: str
    reference: str | None


class StatementLineView(BaseModel):
    id: uuid.UUID
    posted_on: date
    description: str
    amount: Decimal
    balance: Decimal | None
    draw_id: uuid.UUID | None
    suggested_draw_id: uuid.UUID | None = None


class UndoView(BaseModel):
    """What undoing an escrow import removed."""

    units: int
    payments: int
    statement_lines: int


class MatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draw_id: uuid.UUID | None = None


class EscrowView(BaseModel):
    account: AccountView | None
    stages: list[StageView]
    expected: ExpectedView
    certificates: list[CertificateView]
    warnings: list[WarningView]
    money: MoneyView | None


DrawStatus = Literal["draft", "submitted", "approved", "rejected", "paid"]


class EvidenceIn(BaseModel):
    """A file or an existing document, exactly one of them."""

    model_config = ConfigDict(extra="forbid")

    file_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.file_id is None) == (self.document_id is None):
            raise ValueError("evidence sets exactly one of file_id and document_id")
        return self


class DrawIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage_id: uuid.UUID
    requested_amount: Money | None = None
    collected_to_date: Money | None = None
    collected_as_of: date | None = None
    certificate_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    evidence: list[EvidenceIn] = Field(default_factory=list, max_length=50)


REPORT_TEXT_MAX: Final = 8000


class DrawChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: DrawStatus | None = None
    requested_amount: Money | None = None
    # A draft's collected figure and its date; the suggestion is worked out again from them.
    collected_to_date: Money | None = None
    collected_as_of: date | None = None
    amount_paid: Money | None = None
    decision_note: str | None = Field(default=None, max_length=4000)
    certificate_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    evidence: list[EvidenceIn] | None = Field(default=None, max_length=50)
    report_text_en: str | None = Field(default=None, max_length=REPORT_TEXT_MAX)
    report_text_ar: str | None = Field(default=None, max_length=REPORT_TEXT_MAX)


class DrawSummary(BaseModel):
    id: uuid.UUID
    stage_id: uuid.UUID
    stage_name: str
    status: DrawStatus
    requested_amount: Decimal
    suggested_amount: Decimal | None
    amount_paid: Decimal | None
    expected_pct: Decimal | None
    created_at: datetime
    submitted_at: datetime | None


class Bilingual(BaseModel):
    en: str
    ar: str


class DrawView(DrawSummary):
    collected_to_date: Decimal | None
    collected_as_of: date | None
    schedule_update_id: uuid.UUID | None
    decision_note: str | None
    approved_at: datetime | None
    rejected_at: datetime | None
    paid_at: datetime | None
    certificate_ids: list[uuid.UUID]
    evidence: list[EvidenceIn]
    suggestion_explained: Bilingual
    report_text_en: str | None
    report_text_ar: str | None
    report_source: str | None  # template | ai; an edit keeps it as it was
