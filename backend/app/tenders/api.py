"""The tender API: tenders of a project, their documents, BOQ, bidders and priced bids.

Every route is under the one licence guard, ``module_guard("tender_analysis")``. Reading needs
``CAN_READ``; every change (create, edit, attach, import) needs ``CAN_DECIDE``, which is the
contracts manager (and admin, who always passes). There is no project manager role in
``app.roles``. The two upload routes check the token, the licence and the role before the body
is read (``TenderUploadRoute``), as the PMO import upload does.

A BOQ can be imported again, replacing every item, only while the tender has no bids (409
``bids_exist`` after). A bidder's priced BOQ is matched to the items by ref, then by description
(``app.tenders.importing``); importing it again replaces that bid's rates. Amounts are decimal
strings. Nothing here computes a total or a score: that is ``app.tenders.rules``.

Levelling: ``POST /tenders/{id}/levelling/run`` (an editor) runs the rules and stores their
findings (``app.tenders.levelling``); ``GET /tenders/{id}/levelling`` and ``GET
/tenders/{id}/findings`` are for every reader; ``PATCH /findings/{id}`` (an editor) accepts,
dismisses or reopens a finding.
"""

import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Final, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.models import Document
from app.documents.router import SizeLimitedRoute
from app.licensing.enforce import LicenceDenied, licence_denied_handler, module_guard
from app.projects.models import Project
from app.roles import CAN_DECIDE, CAN_READ, ForbiddenError, forbidden_handler, require_roles
from app.tenders.importing import (
    MESSAGES as IMPORT_MESSAGES,
)
from app.tenders.importing import (
    BidImport,
    BoqImport,
    TenderImportError,
    read_boq,
    read_priced_bid,
)
from app.tenders.levelling import LevellingView, levelling_view, run_rules
from app.tenders.models import (
    Bid,
    Bidder,
    BidRate,
    BoqItem,
    DocumentRole,
    FindingKind,
    FindingStatus,
    Tender,
    TenderDocument,
    TenderFinding,
)

MODULE: Final = "tender_analysis"
# A BOQ or priced bid is a spreadsheet of a few thousand rows; it is read in memory.
UPLOAD_MAX_BYTES: Final = 20 * 1024 * 1024
_CHUNK: Final = 1024 * 1024

Readers = Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
Editors = Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]

ErrorCode = Literal[
    "too_large",
    "wrong_file_type",
    "not_tabular",
    "no_header",
    "no_description",
    "no_rate",
    "no_items",
    "bids_exist",
    "no_boq",
    "bidder_exists",
]
MESSAGES: Final[dict[ErrorCode, str]] = {
    "too_large": "This file is over 20 MB.",
    "no_items": "No BOQ items were found in this file.",
    "bids_exist": "The BOQ can't be replaced once bids have been imported.",
    "no_boq": "Import the tender's BOQ before a priced bid.",
    "bidder_exists": "This tender already has a bidder with that name.",
}
MESSAGES.update({code: text for code, text in IMPORT_MESSAGES.items()})
_STATUS: Final[dict[ErrorCode, int]] = {
    "too_large": 413,
    "wrong_file_type": 415,
    "bids_exist": 409,
    "no_boq": 409,
    "bidder_exists": 409,
}


class TenderError(Exception):
    """A refused tender request: answered ``{"detail", "code"}``."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code: ErrorCode = code

    @property
    def status(self) -> int:
        return _STATUS.get(self.code, 422)


async def tender_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, TenderError)
    return JSONResponse(
        status_code=exc.status, content={"detail": MESSAGES[exc.code], "code": exc.code}
    )


class TenderUploadRoute(SizeLimitedRoute):
    """The token, the licence (module, read-only, seat) and the editor role are checked before
    Starlette spools the body, then the size checks of ``SizeLimitedRoute``. Same 401 / 403
    bodies as the dependencies, which still run on the route."""

    max_bytes: ClassVar[int] = UPLOAD_MAX_BYTES
    too_large_message: ClassVar[str] = MESSAGES["too_large"]

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        size_checked = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                user = await current_user(request.headers.get("authorization"))
                await module_guard(MODULE)(request, user)
                await require_roles(*CAN_DECIDE)(request, user)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            except LicenceDenied as exc:
                return await licence_denied_handler(request, exc)
            except ForbiddenError as exc:
                return await forbidden_handler(request, exc)
            return await size_checked(request)

        return handler


router = APIRouter(tags=["tenders"], dependencies=[Depends(module_guard(MODULE))])
upload_router = APIRouter(tags=["tenders"], route_class=TenderUploadRoute)

EditableStatus = Literal["draft", "issued", "evaluating", "cancelled"]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
Weight = Annotated[Decimal, Field(ge=0, le=100)]


class TenderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    currency: Currency = "SAR"
    commercial_weight: Weight = Decimal(70)


class TenderPatch(BaseModel):
    """What can be edited. ``awarded`` is set by the award, not here."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: EditableStatus | None = None
    currency: Currency | None = None
    commercial_weight: Weight | None = None


class TenderDocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: uuid.UUID
    role: DocumentRole


class BidderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)


class BidderPatch(BaseModel):
    """``technical_score`` 0-100; send null to clear it."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    technical_score: Annotated[Decimal, Field(ge=0, le=100)] | None = None


class TenderSummary(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    status: str
    currency: str
    bidder_count: int
    item_count: int
    created_at: datetime
    updated_at: datetime


class TenderDocumentView(BaseModel):
    document_id: uuid.UUID
    title: str
    role: str


class BidView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    submitted_on: date | None
    source_filename: str | None
    stated_total: Decimal | None
    currency: str | None
    letter_document_id: uuid.UUID | None
    created_at: datetime


class BidderView(BaseModel):
    id: uuid.UUID
    tender_id: uuid.UUID
    name: str
    technical_score: Decimal | None
    created_at: datetime
    bid: BidView | None


class TenderView(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    status: str
    currency: str
    commercial_weight: Decimal
    awarded_bidder_id: uuid.UUID | None
    created_by: str
    created_at: datetime
    updated_at: datetime
    item_count: int
    documents: list[TenderDocumentView]
    bidders: list[BidderView]


class BoqItemView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    seq: int
    ref: str | None
    section: str | None
    description: str
    unit: str | None
    quantity: Decimal | None
    library_item_id: uuid.UUID | None


class BoqImportView(BaseModel):
    imported: int
    sections: list[str]
    skipped: int
    header_row: int | None
    warnings: list[str]


class UnmatchedRowView(BaseModel):
    row: int
    ref: str | None
    description: str
    rate: Decimal | None
    amount: Decimal | None
    reason: Literal["no_match", "duplicate"]


class BidImportView(BaseModel):
    bid_id: uuid.UUID
    matched: int
    matched_by_ref: int
    matched_by_description: int
    unpriced_items: int
    unmatched_rows: list[UnmatchedRowView]
    stated_total: Decimal | None
    skipped: int
    warnings: list[str]


# --- helpers --------------------------------------------------------------------------------


async def _tender_or_404(
    session: AsyncSession, tender_id: uuid.UUID, *, lock: bool = False
) -> Tender:
    # Row-level security hides other tenants' rows, so they look exactly like missing ones.
    statement = select(Tender).where(Tender.id == tender_id)
    tender = (
        await session.execute(statement.with_for_update() if lock else statement)
    ).scalar_one_or_none()
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found.")
    return tender


async def _bidder_or_404(session: AsyncSession, bidder_id: uuid.UUID) -> Bidder:
    bidder = (
        await session.execute(select(Bidder).where(Bidder.id == bidder_id))
    ).scalar_one_or_none()
    if bidder is None:
        raise HTTPException(status_code=404, detail="Bidder not found.")
    return bidder


async def _document_exists(session: AsyncSession, document_id: uuid.UUID) -> None:
    found = (
        await session.execute(select(Document.id).where(Document.id == document_id))
    ).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail="Document not found.")


async def _bidder_view(session: AsyncSession, bidder: Bidder) -> BidderView:
    bid = (
        await session.execute(select(Bid).where(Bid.bidder_id == bidder.id))
    ).scalar_one_or_none()
    return BidderView(
        id=bidder.id,
        tender_id=bidder.tender_id,
        name=bidder.name,
        technical_score=bidder.technical_score,
        created_at=bidder.created_at,
        bid=BidView.model_validate(bid) if bid is not None else None,
    )


async def _tender_view(session: AsyncSession, tender: Tender) -> TenderView:
    documents = await session.execute(
        select(TenderDocument.document_id, Document.title, TenderDocument.role)
        .join(
            Document,
            (Document.tenant_id == TenderDocument.tenant_id)
            & (Document.id == TenderDocument.document_id),
        )
        .where(TenderDocument.tender_id == tender.id)
        .order_by(TenderDocument.created_at, TenderDocument.document_id)
    )
    bidders = (
        await session.execute(
            select(Bidder)
            .where(Bidder.tender_id == tender.id)
            .order_by(Bidder.created_at, Bidder.id)
        )
    ).scalars()
    item_count = (
        await session.execute(select(func.count()).where(BoqItem.tender_id == tender.id))
    ).scalar_one()
    return TenderView(
        id=tender.id,
        project_id=tender.project_id,
        title=tender.title,
        status=tender.status,
        currency=tender.currency,
        commercial_weight=tender.commercial_weight,
        awarded_bidder_id=tender.awarded_bidder_id,
        created_by=tender.created_by,
        created_at=tender.created_at,
        updated_at=tender.updated_at,
        item_count=item_count,
        documents=[
            TenderDocumentView(document_id=d.document_id, title=d.title, role=d.role)
            for d in documents
        ],
        bidders=[await _bidder_view(session, b) for b in list(bidders)],
    )


async def _read_upload(upload: UploadFile) -> tuple[bytes, str]:
    """The uploaded file, read up to ``UPLOAD_MAX_BYTES`` (413 past it, whatever the declared
    Content-Length said), and its name."""
    chunks: list[bytes] = []
    size = 0
    while chunk := await upload.read(_CHUNK):
        size += len(chunk)
        if size > UPLOAD_MAX_BYTES:
            raise TenderError("too_large")
        chunks.append(chunk)
    return b"".join(chunks), (upload.filename or "upload").replace("\\", "/").rsplit("/", 1)[-1][
        :255
    ]


def _refused(exc: TenderImportError) -> TenderError:
    return TenderError(exc.code)


# --- tenders --------------------------------------------------------------------------------


@router.get("/projects/{project_id}/tenders")
async def list_tenders(project_id: uuid.UUID, user: Readers) -> list[TenderSummary]:
    """The project's tenders, newest first, with how many bidders and BOQ items each has."""
    async with tenant_session(user.tenant_id) as session:
        project = (
            await session.execute(select(Project.id).where(Project.id == project_id))
        ).scalar_one_or_none()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        bidders = (
            select(func.count())
            .where(Bidder.tender_id == Tender.id)
            .correlate(Tender)
            .scalar_subquery()
        )
        items = (
            select(func.count())
            .where(BoqItem.tender_id == Tender.id)
            .correlate(Tender)
            .scalar_subquery()
        )
        rows = await session.execute(
            select(Tender, bidders.label("bidders"), items.label("items"))
            .where(Tender.project_id == project_id)
            .order_by(Tender.created_at.desc(), Tender.id)
        )
        return [
            TenderSummary(
                id=t.id,
                project_id=t.project_id,
                title=t.title,
                status=t.status,
                currency=t.currency,
                bidder_count=b,
                item_count=i,
                created_at=t.created_at,
                updated_at=t.updated_at,
            )
            for t, b, i in rows
        ]


@router.post("/projects/{project_id}/tenders", status_code=201)
async def create_tender(project_id: uuid.UUID, body: TenderIn, user: Editors) -> TenderView:
    async with tenant_session(user.tenant_id) as session:
        project = (
            await session.execute(select(Project.id).where(Project.id == project_id))
        ).scalar_one_or_none()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        tender = Tender(
            tenant_id=user.tenant_id,
            project_id=project_id,
            title=body.title,
            currency=body.currency,
            commercial_weight=body.commercial_weight,
            created_by=user.user_id,
        )
        session.add(tender)
        await session.flush()
        await session.refresh(tender)
        await record_event(
            session,
            user,
            "tender.created",
            "tender",
            str(tender.id),
            data={"project_id": str(project_id), "title": body.title},
        )
        return await _tender_view(session, tender)


@router.get("/tenders/{tender_id}")
async def get_tender(tender_id: uuid.UUID, user: Readers) -> TenderView:
    async with tenant_session(user.tenant_id) as session:
        return await _tender_view(session, await _tender_or_404(session, tender_id))


@router.patch("/tenders/{tender_id}")
async def update_tender(tender_id: uuid.UUID, body: TenderPatch, user: Editors) -> TenderView:
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
        for key, value in changes.items():
            setattr(tender, key, value)
        if changes:
            await session.flush()
            await session.refresh(tender)
            await record_event(
                session,
                user,
                "tender.updated",
                "tender",
                str(tender_id),
                data={k: str(v) for k, v in changes.items()},
            )
        return await _tender_view(session, tender)


@router.post("/tenders/{tender_id}/documents")
async def attach_document(
    tender_id: uuid.UUID, body: TenderDocumentIn, user: Editors
) -> TenderView:
    """Attach a stored document in a role; attaching it again changes its role."""
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id)
        await _document_exists(session, body.document_id)
        statement = insert(TenderDocument).values(
            tenant_id=user.tenant_id,
            tender_id=tender_id,
            document_id=body.document_id,
            role=body.role,
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=["tender_id", "document_id"], set_={"role": body.role}
            )
        )
        await record_event(
            session,
            user,
            "tender.document_attached",
            "tender",
            str(tender_id),
            data={"document_id": str(body.document_id), "role": body.role},
        )
        return await _tender_view(session, tender)


# --- BOQ ------------------------------------------------------------------------------------


@upload_router.post("/tenders/{tender_id}/boq")
async def import_boq(
    tender_id: uuid.UUID, file: Annotated[UploadFile, File()], user: Editors
) -> BoqImportView:
    """Replace the tender's BOQ items with the file's, while the tender has no bids."""
    data, filename = await _read_upload(file)
    # Read on the event-loop thread: the CSV reader's field limit is process-wide (see
    # ``app.pmo.unifier``), so no two threads may read a CSV at once.
    try:
        boq: BoqImport = read_boq(data, filename)
    except TenderImportError as exc:
        raise _refused(exc) from None
    if not boq.items:
        raise TenderError("no_items")
    async with tenant_session(user.tenant_id) as session:
        # The lock orders this against a bid import on the same tender.
        await _tender_or_404(session, tender_id, lock=True)
        has_bid = (
            await session.execute(select(Bid.id).where(Bid.tender_id == tender_id).limit(1))
        ).first()
        if has_bid is not None:
            raise TenderError("bids_exist")
        await session.execute(delete(BoqItem).where(BoqItem.tender_id == tender_id))
        session.add_all(
            BoqItem(
                tenant_id=user.tenant_id,
                tender_id=tender_id,
                seq=row.seq,
                ref=row.ref,
                section=row.section,
                description=row.description,
                unit=row.unit,
                quantity=row.quantity,
            )
            for row in boq.items
        )
        await record_event(
            session,
            user,
            "tender.boq_imported",
            "tender",
            str(tender_id),
            data={"filename": filename, "items": len(boq.items), "skipped": boq.skipped},
        )
    return BoqImportView(
        imported=len(boq.items),
        sections=boq.sections,
        skipped=boq.skipped,
        header_row=boq.header_row,
        warnings=boq.warnings,
    )


@router.get("/tenders/{tender_id}/boq")
async def get_boq(tender_id: uuid.UUID, user: Readers) -> list[BoqItemView]:
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        items = (
            await session.execute(
                select(BoqItem).where(BoqItem.tender_id == tender_id).order_by(BoqItem.seq)
            )
        ).scalars()
        return [BoqItemView.model_validate(item) for item in items]


# --- bidders and bids -----------------------------------------------------------------------


@router.post("/tenders/{tender_id}/bidders", status_code=201)
async def add_bidder(tender_id: uuid.UUID, body: BidderIn, user: Editors) -> BidderView:
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id, lock=True)
        name = " ".join(body.name.split())
        taken = (
            await session.execute(
                select(Bidder.id).where(Bidder.tender_id == tender_id, Bidder.name == name)
            )
        ).first()
        if taken is not None:
            raise TenderError("bidder_exists")
        bidder = Bidder(tenant_id=user.tenant_id, tender_id=tender_id, name=name)
        session.add(bidder)
        await session.flush()
        await session.refresh(bidder)
        await record_event(
            session,
            user,
            "tender.bidder_added",
            "bidder",
            str(bidder.id),
            data={"tender_id": str(tender_id), "name": name},
        )
        return await _bidder_view(session, bidder)


@router.patch("/bidders/{bidder_id}")
async def update_bidder(bidder_id: uuid.UUID, body: BidderPatch, user: Editors) -> BidderView:
    async with tenant_session(user.tenant_id) as session:
        bidder = await _bidder_or_404(session, bidder_id)
        await _tender_or_404(session, bidder.tender_id, lock=True)
        sent = body.model_fields_set
        changes: dict[str, str | None] = {}
        if "name" in sent and body.name is not None:
            name = " ".join(body.name.split())
            if name != bidder.name:
                taken = (
                    await session.execute(
                        select(Bidder.id).where(
                            Bidder.tender_id == bidder.tender_id, Bidder.name == name
                        )
                    )
                ).first()
                if taken is not None:
                    raise TenderError("bidder_exists")
                bidder.name = name
                changes["name"] = name
        if "technical_score" in sent:
            bidder.technical_score = body.technical_score
            score = body.technical_score
            changes["technical_score"] = None if score is None else str(score)
        if changes:
            await session.flush()
            await session.refresh(bidder)  # the score as stored (numeric(18, 4))
            await record_event(
                session, user, "tender.bidder_updated", "bidder", str(bidder_id), data=changes
            )
        return await _bidder_view(session, bidder)


@upload_router.post("/bidders/{bidder_id}/bid")
async def import_bid(
    bidder_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    user: Editors,
    letter_document_id: Annotated[uuid.UUID | None, Form()] = None,
    submitted_on: Annotated[date | None, Form()] = None,
) -> BidImportView:
    """Import the bidder's priced BOQ (replacing its earlier one) and report how it matched.

    Every BOQ item gets a rate row: the bidder's rate, amount and note when a row matched it,
    nulls when the bidder left it out. ``letter_document_id`` is the covering letter.
    """
    data, filename = await _read_upload(file)
    async with tenant_session(user.tenant_id) as session:
        bidder = await _bidder_or_404(session, bidder_id)
        tender = await _tender_or_404(session, bidder.tender_id, lock=True)
        if letter_document_id is not None:
            await _document_exists(session, letter_document_id)
        items = list(
            (
                await session.execute(
                    select(BoqItem).where(BoqItem.tender_id == tender.id).order_by(BoqItem.seq)
                )
            ).scalars()
        )
        if not items:
            raise TenderError("no_boq")
        try:
            result: BidImport = read_priced_bid(data, filename, items)
        except TenderImportError as exc:
            raise _refused(exc) from None

        bid = (
            await session.execute(select(Bid).where(Bid.bidder_id == bidder_id))
        ).scalar_one_or_none()
        if bid is None:
            bid = Bid(tenant_id=user.tenant_id, tender_id=tender.id, bidder_id=bidder_id)
            session.add(bid)
        bid.source_filename = filename
        bid.stated_total = result.stated_total
        bid.letter_document_id = letter_document_id
        bid.submitted_on = submitted_on
        bid.currency = tender.currency
        await session.flush()
        await session.execute(delete(BidRate).where(BidRate.bid_id == bid.id))
        priced = {rate.boq_item_id: rate for rate in result.rates}
        session.add_all(
            BidRate(
                tenant_id=user.tenant_id,
                tender_id=tender.id,
                bid_id=bid.id,
                boq_item_id=item.id,
                rate=priced[item.id].rate if item.id in priced else None,
                amount=priced[item.id].amount if item.id in priced else None,
                note=priced[item.id].note if item.id in priced else None,
            )
            for item in items
        )
        unpriced = sum(1 for item in items if item.id not in priced or priced[item.id].rate is None)
        by_ref = sum(1 for rate in result.rates if rate.matched_by == "ref")
        await record_event(
            session,
            user,
            "tender.bid_imported",
            "bid",
            str(bid.id),
            data={
                "bidder_id": str(bidder_id),
                "filename": filename,
                "matched": len(result.rates),
                "unmatched": len(result.unmatched_rows),
            },
        )
        return BidImportView(
            bid_id=bid.id,
            matched=len(result.rates),
            matched_by_ref=by_ref,
            matched_by_description=len(result.rates) - by_ref,
            unpriced_items=unpriced,
            unmatched_rows=[
                UnmatchedRowView(
                    row=r.row,
                    ref=r.ref,
                    description=r.description,
                    rate=r.rate,
                    amount=r.amount,
                    reason=r.reason,
                )
                for r in result.unmatched_rows
            ],
            stated_total=result.stated_total,
            skipped=result.skipped,
            warnings=result.warnings,
        )


# --- levelling and findings ----------------------------------------------------------------

_SEVERITY_ORDER: Final = {"high": 0, "medium": 1, "low": 2}


class FindingView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tender_id: uuid.UUID
    bid_id: uuid.UUID | None
    boq_item_id: uuid.UUID | None
    kind: str
    severity: str
    source: str
    title: str
    detail: str | None
    figures: dict[str, Any] | None
    citations: list[dict[str, Any]]
    status: str
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


class FindingPatch(BaseModel):
    """Accept or dismiss a finding; ``open`` reopens it and clears the decision."""

    model_config = ConfigDict(extra="forbid")

    status: FindingStatus


@router.post("/tenders/{tender_id}/levelling/run")
async def run_levelling(tender_id: uuid.UUID, user: Editors) -> LevellingView:
    """Run the rules (``app.tenders.rules``) and replace the rule findings, keeping people's
    decisions on findings that are found again."""
    async with tenant_session(user.tenant_id) as session:
        try:
            view = await run_rules(session, tender_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="Tender not found.") from None
        await record_event(
            session,
            user,
            "tender.levelling_run",
            "tender",
            str(tender_id),
            data={"bids": len(view.bids), "open_findings": view.open_findings},
        )
        return view


@router.get("/tenders/{tender_id}/levelling")
async def get_levelling(tender_id: uuid.UUID, user: Readers) -> LevellingView:
    async with tenant_session(user.tenant_id) as session:
        try:
            return await levelling_view(session, tender_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="Tender not found.") from None


@router.get("/tenders/{tender_id}/findings")
async def list_findings(
    tender_id: uuid.UUID,
    user: Readers,
    kind: FindingKind | None = None,
    bid: uuid.UUID | None = None,
    status: FindingStatus | None = None,
) -> list[FindingView]:
    """The tender's findings, rule and AI, most severe first."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        statement = select(TenderFinding).where(TenderFinding.tender_id == tender_id)
        if kind is not None:
            statement = statement.where(TenderFinding.kind == kind)
        if bid is not None:
            statement = statement.where(TenderFinding.bid_id == bid)
        if status is not None:
            statement = statement.where(TenderFinding.status == status)
        found = (
            await session.execute(statement.order_by(TenderFinding.created_at, TenderFinding.id))
        ).scalars()
        ordered = sorted(found, key=lambda f: (_SEVERITY_ORDER.get(f.severity, 3), f.kind))
        return [FindingView.model_validate(f) for f in ordered]


@router.patch("/findings/{finding_id}")
async def decide_finding(finding_id: uuid.UUID, body: FindingPatch, user: Editors) -> FindingView:
    async with tenant_session(user.tenant_id) as session:
        finding = (
            await session.execute(
                select(TenderFinding).where(TenderFinding.id == finding_id).with_for_update()
            )
        ).scalar_one_or_none()
        if finding is None:
            raise HTTPException(status_code=404, detail="Finding not found.")
        previous = finding.status
        finding.status = body.status
        if body.status == "open":
            finding.decided_by = None
            finding.decided_at = None
        else:
            finding.decided_by = user.user_id
            finding.decided_at = datetime.now(UTC)
        await session.flush()
        await session.refresh(finding)
        await record_event(
            session,
            user,
            "tender.finding_decided",
            "tender_finding",
            str(finding_id),
            data={
                "tender_id": str(finding.tender_id),
                "kind": finding.kind,
                "from": previous,
                "to": body.status,
            },
        )
        return FindingView.model_validate(finding)


router.include_router(upload_router)
