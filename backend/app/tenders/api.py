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

Plugs (``app.tenders.plugs``; ruling R14: refused with 409 ``tender_decided`` once the tender
is awarded or cancelled, as is a change of ``rank_basis``): ``POST /tenders/{id}/plugs`` (an
editor) plugs a bid's missing
rate for an item, from the item's median, its confirmed benchmark or a typed rate with a note;
``POST /plugs/{id}/remove`` (an editor) marks a plug removed (it is kept). Each runs the rules
again, so the missing-rate finding shows the plug, and answers with the levelling table. ``GET
/tenders/{id}/plugs`` (every reader) lists every plug of the tender, removed ones too: the
audit trail. ``PATCH /tenders/{id}`` with ``rank_basis`` (``corrected`` or ``normalised``)
chooses the total the ranking uses. Importing a bid again removes (as ``system``, audited)
the active plugs on cells the new import prices.

Award: ``PATCH /tenders/{id}`` with ``status="awarded"`` and ``awarded_bidder_id`` (a bidder of
the tender with a bid) sets the award and adds the winning bid's priced items to the rate
library as ``history`` (``app.tenders.library.add_history``); repeating the same award adds
nothing. After an award the status can only become ``cancelled`` (409 ``award_final``), and a
different winner is refused (409 ``already_awarded``). The status moves draft -> issued ->
evaluating -> awarded or cancelled (forward only); cancelled is terminal; anything else is 409
``bad_transition`` (ruling R22).

Decided is final (rulings R15, R22): on an awarded or cancelled tender, 409 ``tender_decided``
answers a bid import, a PDF bid upload, an extraction confirm, a change of ``commercial_weight``,
``currency``, ``rank_basis`` or a technical score, the opening of either envelope, a submission
link's issue, rotation or revocation, a deadline change, and a plug added or removed. Each is
checked after the tender's row is locked. Reads still work.

Rate library (company level): ``POST /rate-library/upload`` (an editor) adds a market price
list; ``GET /rate-library`` is for every reader; ``DELETE /rate-library/{id}`` (an editor)
removes a market or AI-estimate entry, never history (409 ``history_kept``). ``POST
/match-proposals/{id}/accept`` and ``/dismiss`` (an editor) decide a proposed benchmark: accepting
sets the item's confirmed ``library_item_id``. ``GET /tenders/{id}/match-proposals?status=`` (every
reader) lists a tender's proposals with their BOQ item and library entry.

Deep-model jobs (``app.tenders.ai_jobs``, the AI console job ``analysis``): ``POST
/tenders/{id}/check``, ``POST /bids/{id}/analyse`` and ``POST /tenders/{id}/recommendation`` (an
editor) queue a run and answer 202 with it; a run of the same kind (and bid) still going is
409 ``run_in_progress``. A check needs a tender document (409 ``no_documents``), an analysis the
bid's covering letter (409 ``no_letter``), a recommendation a bid (409 ``no_bids``). ``GET
/tenders/{id}/recommendation`` gives the latest recommendation run and the latest drafts (EN and
AR, with the model, the time and the figures they were written from); ``GET
/tenders/{id}/ai-estimate?bid_id=`` the estimated cost of each AI button (tokens, USD, model);
``GET /tenders/{id}/ai-runs`` the latest run of each kind and bid. ``POST
/bids/{id}/risk-check`` (an editor, ``app.tenders.deep_jobs``) queues the risk vs. exclusion
cross-check of the bid: 409
``tender_decided`` on a decided tender, 409 ``no_letter`` without the bid's letter, 422
``no_contract_documents`` without a tender document in the role ``contract`` or
``specification``. ``POST /tenders/{id}/explain-outliers`` (an editor) queues the explanation
of the open outliers (findings of kind ``outlier_bidders``, ``outlier_benchmark`` or
``unbalanced``): 409 ``tender_decided`` on a decided tender, 422 ``no_outliers`` when none is
open. The notes land on the findings as ``ai_note`` with ``ai_note_citations``. Every run shows
``unverified_count``: findings the checking pass did not support, which were not stored.

The tender assistant (``tender_question``): ``POST /tenders/{id}/questions`` with ``{question,
thread_id?}`` (every reader: asking is a read, so a decided tender takes questions too) queues
the answer and gives 202 with the question and its run; a follow-up in a thread whose last
question is still being answered is 409 ``run_in_progress`` (other threads may run), and an
unknown thread 404. ``GET /tenders/{id}/questions?thread_id=`` lists the questions with their
answers (parts with citations), oldest first; ``GET /tenders/{id}/threads`` the threads, the
most recently asked first.

A priced BOQ from a PDF or a scan (``bid_pdf_extract``): ``POST /bidders/{id}/bid-pdf`` (an
editor, multipart ``file``) files the PDF as a document (``app.documents.intake``) and queues the
deep-model extraction (202 with the run). A scan with no text layer is accepted: the run reads
it when the model reads page images, and fails ``no_text_layer`` when it would need text. 409
``no_boq`` without a BOQ, ``draft_open`` while the bidder has an open draft, ``run_in_progress``
while an extraction of the bidder runs. The run keeps the rows it read as an extraction draft: ``GET
/tenders/{id}/extraction-drafts`` and ``GET /extraction-drafts/{id}`` (every reader) show it,
each row with its page citation and ``check`` (quantity x rate is not the amount, by the rules'
arithmetic tolerance). An editor edits the rows with ``PATCH /extraction-drafts/{id}`` (the
draft's own rows only, 422 ``unknown_row``: a new row would have no citation), then ``POST
/extraction-drafts/{id}/confirm`` imports them through the bid import (the same reading,
matching and storing as a spreadsheet, ``app.tenders.importing.read_priced_rows``), or ``POST
/extraction-drafts/{id}/discard`` drops them. A closed draft is 409 ``draft_closed``. No
extracted number reaches the bid or the rules before the confirmation.

Sealed submission (``app.tenders.submission``, whose public route ``/submit/{token}`` is
outside this router: no sign-in, no licence guard). An editor sets the deadline with ``PUT
/tenders/{id}/submission-deadline`` (a time with its zone, in the future: 422
``deadline_past``; once a bidder has uploaded it can only be extended, 409 ``deadline_locked``;
409 ``envelopes_opened`` once an envelope is opened) and gives a bidder its link with ``POST
/bidders/{id}/submission-link`` (201 with the token, shown this once; again rotates it; 409
``no_deadline`` without a deadline, ``submission_closed`` past it, ``tender_decided`` on an
awarded or cancelled tender) or revokes it with ``DELETE``. ``GET /tenders/{id}/submissions``
(every reader) shows each bidder's link state and envelopes: until a kind is opened, only how
many files came and when the last one did. ``POST /tenders/{id}/envelopes/technical/open`` (an
editor; after the deadline, else 409 ``before_deadline``) opens the technical envelopes. ``POST
/tenders/{id}/envelopes/commercial/open`` opens the commercial ones after the technical ones
(409 ``technical_not_opened``) once every bidder who submitted has a technical score (409
``scores_missing``), or earlier with an ``override_reason`` (audited as
``tender.commercial_override``); it then runs the bid import on each bidder's latest priced BOQ
(``.xlsx`` or ``.csv``), files the envelope's latest PDF as a document and links it as the bid's
covering letter (ruling R16), and answers each import's report or refusal code. Opening twice is 409
``already_opened``. ``GET /envelope-files/{id}`` (every reader) gives an opened file, and 404
while it is sealed. Each of these is audited.
"""

import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Final, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.intake import MESSAGES as INTAKE_MESSAGES
from app.documents.intake import IntakeError, ingest_pdf
from app.documents.models import Document
from app.documents.router import SizeLimitedRoute, get_object_store
from app.documents.storage import ObjectStore
from app.licensing.enforce import LicenceDenied, licence_denied_handler, module_guard
from app.projects.models import Project
from app.qa.service import PartView
from app.roles import CAN_DECIDE, CAN_READ, ForbiddenError, forbidden_handler, require_roles
from app.tenants.settings import get_work_settings
from app.tenders import submission
from app.tenders.ai_jobs import RUNNING, RunInProgress, latest_run, request_run, shown
from app.tenders.deep_jobs import CONTRACT_ROLES, OUTLIER_KINDS, question_language
from app.tenders.estimate import EstimateView, tender_estimate
from app.tenders.importing import (
    MESSAGES as IMPORT_MESSAGES,
)
from app.tenders.importing import (
    ROW_KEYS,
    BidImport,
    BoqImport,
    ImportWarning,
    TenderImportError,
    parse_number,
    read_boq,
    read_priced_bid,
    read_priced_rows,
)
from app.tenders.levelling import LevellingView, item_medians, levelling_view, run_rules
from app.tenders.library import (
    LIBRARY_MESSAGES,
    LibraryImportError,
    MarketImport,
    add_history,
    read_market_rates,
)
from app.tenders.models import (
    QUESTION_MAX_LENGTH,
    Bid,
    Bidder,
    BidExtractionDraft,
    BidPlug,
    BidRate,
    BoqItem,
    DocumentRole,
    EnvelopeFile,
    EnvelopeKind,
    FindingKind,
    FindingStatus,
    LibrarySource,
    PlugBasis,
    ProposalStatus,
    RankBasis,
    RateLibraryItem,
    RunKind,
    Tender,
    TenderAiRun,
    TenderDocument,
    TenderFinding,
    TenderMatchProposal,
    TenderQuestion,
    TenderStatus,
)
from app.tenders.plugs import (
    DECIDED_STATUSES,
    PLUG_CONFLICTS,
    PLUG_MESSAGES,
    PlugError,
    PlugErrorCode,
    PlugView,
    add_plug,
    remove_plug,
    remove_priced_plugs,
)
from app.tenders.prompts import MAX_EXTRACT_ROWS
from app.tenders.rules import amount_is_off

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
    "award_needs_bidder",
    "bidder_needs_award",
    "no_bid",
    "already_awarded",
    "award_final",
    "tender_cancelled",
    "history_kept",
    "library_wrong_file_type",
    "library_not_tabular",
    "library_no_header",
    "library_no_description",
    "library_no_rate",
    "library_no_rows",
    "run_in_progress",
    "no_documents",
    "no_letter",
    "no_contract_documents",
    "no_outliers",
    "no_bids",
    "tender_decided",
    "bad_transition",
    "no_deadline",
    "submission_closed",
    "before_deadline",
    "already_opened",
    "technical_not_opened",
    "scores_missing",
    "envelopes_opened",
    "deadline_past",
    "deadline_locked",
    "not_pdf",
    "too_many_pages",
    "no_text_layer",
    "draft_open",
    "draft_closed",
    "unknown_row",
    "empty_description",
    "document_duplicate",
    PlugErrorCode,
]
MESSAGES: Final[dict[ErrorCode, str]] = {
    "too_large": "This file is over 20 MB.",
    "no_items": "No BOQ items were found in this file.",
    "bids_exist": "The BOQ can't be replaced once bids have been imported.",
    "no_boq": "Import the tender's BOQ before a priced bid.",
    "bidder_exists": "This tender already has a bidder with that name.",
    "award_needs_bidder": "Choose the winning bidder to award the tender.",
    "bidder_needs_award": "A winning bidder is set only with the status awarded.",
    "no_bid": "The winning bidder has no imported bid.",
    "already_awarded": "This tender is already awarded to another bidder.",
    "award_final": "An awarded tender can only be cancelled.",
    "tender_cancelled": "A cancelled tender can't be awarded.",
    "history_kept": "Rates from awarded tenders are kept in the library.",
    "library_no_rows": "No rates were found in this file.",
    "run_in_progress": "This analysis is already running. Wait for it to finish.",
    "no_documents": "Attach the tender documents before running the check.",
    "no_letter": "Upload the bidder's covering letter before analysing the bid.",
    "no_contract_documents": (
        "Attach the contract or the specification to the tender before the risk check."
    ),
    "no_outliers": "No outliers are open. Run the levelling rules first.",
    "no_bids": "Import at least one priced bid before drafting a recommendation.",
    "tender_decided": "This tender has been decided, so it can no longer be changed.",
    "bad_transition": (
        "This status change isn't allowed. A tender goes from draft to issued to evaluating, "
        "then to awarded or cancelled; an awarded tender can only be cancelled, and a cancelled "
        "one stays cancelled."
    ),
    "no_deadline": "Set the submission deadline before sending bidders their links.",
    "submission_closed": "The submission deadline has passed.",
    "before_deadline": "The envelopes open only after the submission deadline.",
    "already_opened": "These envelopes are already open.",
    "technical_not_opened": "Open the technical envelopes before the commercial ones.",
    "scores_missing": (
        "Enter every bidder's technical score first, or give a reason to open the commercial "
        "envelopes now."
    ),
    "envelopes_opened": "The envelopes are open: the submission deadline can't change.",
    "deadline_past": "The submission deadline must be in the future.",
    "deadline_locked": (
        "Bidders have already submitted: the deadline can only be extended, not brought forward."
    ),
    "not_pdf": INTAKE_MESSAGES["not_pdf"],
    "too_many_pages": INTAKE_MESSAGES["too_many_pages"],
    "no_text_layer": (
        "This PDF has no text layer (a scan without text recognition), so it can't be read. "
        "Upload a PDF with selectable text, or the priced BOQ as Excel or CSV."
    ),
    "draft_open": "This bidder has an extraction to review. Confirm or discard it first.",
    "draft_closed": "This extraction is already confirmed or discarded.",
    "unknown_row": "Each row must be one of the extraction's own rows, once.",
    "empty_description": "Every row needs a description. Remove the row instead.",
    "document_duplicate": (
        "This PDF is already uploaded, but the stored copy can't be found. Try again."
    ),
}
MESSAGES.update({code: text for code, text in IMPORT_MESSAGES.items()})
MESSAGES.update({code: text for code, text in PLUG_MESSAGES.items()})
_LIBRARY_CODES: Final[dict[str, ErrorCode]] = {
    "wrong_file_type": "library_wrong_file_type",
    "not_tabular": "library_not_tabular",
    "no_header": "library_no_header",
    "no_description": "library_no_description",
    "no_rate": "library_no_rate",
}
MESSAGES.update({_LIBRARY_CODES[code]: text for code, text in LIBRARY_MESSAGES.items()})
_STATUS: Final[dict[ErrorCode, int]] = {
    "too_large": 413,
    "wrong_file_type": 415,
    "library_wrong_file_type": 415,
    "bids_exist": 409,
    "no_boq": 409,
    "bidder_exists": 409,
    "no_bid": 409,
    "already_awarded": 409,
    "award_final": 409,
    "tender_cancelled": 409,
    "history_kept": 409,
    "run_in_progress": 409,
    "no_documents": 409,
    "no_letter": 409,
    "no_bids": 409,
    "tender_decided": 409,
    "bad_transition": 409,
    "no_deadline": 409,
    "submission_closed": 409,
    "before_deadline": 409,
    "already_opened": 409,
    "technical_not_opened": 409,
    "scores_missing": 409,
    "envelopes_opened": 409,
    "deadline_locked": 409,
    "not_pdf": 415,
    "draft_open": 409,
    "draft_closed": 409,
    "document_duplicate": 409,
    **dict.fromkeys(PLUG_CONFLICTS, 409),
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

Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
Weight = Annotated[Decimal, Field(ge=0, le=100)]


class TenderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    currency: Currency = "SAR"
    commercial_weight: Weight = Decimal(70)


class TenderPatch(BaseModel):
    """What can be edited. ``status="awarded"`` goes with ``awarded_bidder_id``: the award."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: TenderStatus | None = None
    awarded_bidder_id: uuid.UUID | None = None
    currency: Currency | None = None
    commercial_weight: Weight | None = None
    rank_basis: RankBasis | None = None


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
    rank_basis: str
    awarded_bidder_id: uuid.UUID | None
    submission_deadline: datetime | None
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
    warnings: list[ImportWarning]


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
    warnings: list[ImportWarning]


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
        rank_basis=tender.rank_basis,
        awarded_bidder_id=tender.awarded_bidder_id,
        submission_deadline=tender.submission_deadline,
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


async def _company_today(session: AsyncSession, tenant_id: uuid.UUID) -> date:
    zone, _ = await get_work_settings(session, tenant_id)
    return datetime.now(zone).date()


def _refuse_if_decided(tender: Tender) -> None:
    """Rulings R15 and R22: an awarded or cancelled tender is final. Called after the tender's
    row is locked, so a decision made meanwhile is seen."""
    if tender.status in DECIDED_STATUSES:
        raise TenderError("tender_decided")


# The order a tender's status moves in (a step may be skipped); ``cancelled`` is reachable from
# every status but itself and leads nowhere (ruling R22).
_STATUS_ORDER: Final[dict[str, int]] = {"draft": 0, "issued": 1, "evaluating": 2, "awarded": 3}


def _check_status(tender: Tender, status: TenderStatus | None, winner: uuid.UUID | None) -> bool:
    """Whether the patch is a new award; refuses what the tender's state does not allow.

    draft -> issued -> evaluating -> awarded or cancelled (forward only; a step may be
    skipped); awarded -> cancelled only (409 ``award_final``); cancelled is terminal (409
    ``tender_cancelled`` for an award, else ``bad_transition``); a move back is
    ``bad_transition``. Sending the status the tender already has changes nothing."""
    if winner is not None and status != "awarded":
        raise TenderError("bidder_needs_award")
    if status == "awarded" and winner is None:
        raise TenderError("award_needs_bidder")
    if status is None:
        return False
    current = tender.status
    if current == "awarded":
        if status == "awarded":
            if winner != tender.awarded_bidder_id:
                raise TenderError("already_awarded")
            return False  # the same award again: nothing to add
        if status != "cancelled":
            raise TenderError("award_final")
        return False
    if current == "cancelled":
        if status == "cancelled":
            return False
        raise TenderError("tender_cancelled" if status == "awarded" else "bad_transition")
    if status == "cancelled" or status == current:
        return False
    if _STATUS_ORDER[status] < _STATUS_ORDER[current]:
        raise TenderError("bad_transition")
    return status == "awarded"


async def _award(
    session: AsyncSession, user: CurrentUser, tender: Tender, bidder_id: uuid.UUID
) -> None:
    """Award the tender to one of its bidders and add the winning rates to the library."""
    bidder = (
        await session.execute(
            select(Bidder).where(Bidder.id == bidder_id, Bidder.tender_id == tender.id)
        )
    ).scalar_one_or_none()
    if bidder is None:
        raise HTTPException(status_code=404, detail="Bidder not found.")
    bid_id = (
        await session.execute(select(Bid.id).where(Bid.bidder_id == bidder.id))
    ).scalar_one_or_none()
    if bid_id is None:
        raise TenderError("no_bid")
    project_name = (
        await session.execute(select(Project.name).where(Project.id == tender.project_id))
    ).scalar_one()
    awarded_on = await _company_today(session, user.tenant_id)
    tender.status = "awarded"
    tender.awarded_bidder_id = bidder.id
    await session.flush()
    added = await add_history(session, tender, bid_id, project_name=project_name, as_of=awarded_on)
    await record_event(
        session,
        user,
        "tender.awarded",
        "tender",
        str(tender.id),
        data={
            "bidder_id": str(bidder.id),
            "awarded_on": awarded_on.isoformat(),
            "history_added": added,
        },
    )


@router.patch("/tenders/{tender_id}")
async def update_tender(tender_id: uuid.UUID, body: TenderPatch, user: Editors) -> TenderView:
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        # A decided tender's ranking inputs are final; sending the value it has changes nothing.
        final_fields = ("rank_basis", "currency", "commercial_weight")
        if tender.status in DECIDED_STATUSES and any(
            getattr(body, f) is not None and getattr(body, f) != getattr(tender, f)
            for f in final_fields
        ):
            raise TenderError("tender_decided")
        new_award = _check_status(tender, body.status, body.awarded_bidder_id)
        changes: dict[str, Any] = {
            k: v
            for k, v in body.model_dump(exclude_unset=True).items()
            if v is not None and k != "awarded_bidder_id" and not (k == "status" and v == "awarded")
        }
        for key, value in changes.items():
            setattr(tender, key, value)
        if changes:
            await session.flush()
            await record_event(
                session,
                user,
                "tender.updated",
                "tender",
                str(tender_id),
                data={k: str(v) for k, v in changes.items()},
            )
        if new_award:
            assert body.awarded_bidder_id is not None
            await _award(session, user, tender, body.awarded_bidder_id)
        if changes or new_award:
            await session.refresh(tender)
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
        _refuse_if_decided(await _tender_or_404(session, tender_id, lock=True))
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
        tender = await _tender_or_404(session, bidder.tender_id, lock=True)
        sent = body.model_fields_set
        if "technical_score" in sent and body.technical_score != bidder.technical_score:
            _refuse_if_decided(tender)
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
    letter_document_id: Annotated[str | None, Form()] = None,
    submitted_on: Annotated[str | None, Form()] = None,
) -> BidImportView:
    """Import the bidder's priced BOQ (replacing its earlier one) and report how it matched.

    Every BOQ item gets a rate row: the bidder's rate, amount and note when a row matched it,
    nulls when the bidder left it out. ``letter_document_id`` is the covering letter and
    ``submitted_on`` the bid's date: a field left out keeps the bid's earlier value (a re-import
    of the spreadsheet keeps the letter filed when the commercial envelope was opened); a field
    sent as ``none`` clears it (an empty form field reaches FastAPI as left out).
    """
    letter = _form_value(letter_document_id, uuid.UUID, "letter_document_id")
    submitted = _form_value(submitted_on, date.fromisoformat, "submitted_on")
    data, filename = await _read_upload(file)
    async with tenant_session(user.tenant_id) as session:
        bidder = await _bidder_or_404(session, bidder_id)
        tender = await _tender_or_404(session, bidder.tender_id, lock=True)
        _refuse_if_decided(tender)  # ruling R15: so no plug is removed by a re-import either
        if isinstance(letter, uuid.UUID):
            await _document_exists(session, letter)
        items = await _boq_items(session, tender.id)
        if not items:
            raise TenderError("no_boq")
        try:
            result: BidImport = read_priced_bid(data, filename, items)
        except TenderImportError as exc:
            raise _refused(exc) from None
        return await _store_bid(
            session,
            user,
            tender,
            bidder_id,
            items,
            result,
            filename=filename,
            letter_document_id=letter,
            submitted_on=submitted,
        )


class _Keep:
    """A bid field the request left out: the bid keeps its earlier value."""


KEEP: Final = _Keep()
# The explicit marker that clears a kept bid field.
CLEAR: Final = "none"


def _form_value[T](value: str | None, parse: Callable[[str], T], name: str) -> T | None | _Keep:
    """A form field that may be left out (keep), sent as ``none`` (clear) or set."""
    if value is None or not value.strip():
        return KEEP
    if value.strip().lower() == CLEAR:
        return None
    try:
        return parse(value.strip())
    except ValueError:
        raise RequestValidationError(
            [{"type": "value_error", "loc": ("body", name), "msg": "Invalid value", "input": value}]
        ) from None


async def _boq_items(session: AsyncSession, tender_id: uuid.UUID) -> list[BoqItem]:
    return list(
        (
            await session.execute(
                select(BoqItem).where(BoqItem.tender_id == tender_id).order_by(BoqItem.seq)
            )
        ).scalars()
    )


async def _store_bid(
    session: AsyncSession,
    user: CurrentUser,
    tender: Tender,
    bidder_id: uuid.UUID,
    items: list[BoqItem],
    result: BidImport,
    *,
    filename: str,
    letter_document_id: uuid.UUID | None | _Keep = KEEP,
    submitted_on: date | None | _Keep = KEEP,
) -> BidImportView:
    """Write a read priced bid as the bidder's bid (replacing its rates), audited, and report
    how it matched. Shared by the bid upload, the opening of the commercial envelopes and the
    confirmed PDF extraction. ``KEEP`` leaves the letter or date as the earlier bid had it."""
    bid = (
        await session.execute(select(Bid).where(Bid.bidder_id == bidder_id))
    ).scalar_one_or_none()
    if bid is None:
        bid = Bid(tenant_id=user.tenant_id, tender_id=tender.id, bidder_id=bidder_id)
        session.add(bid)
    bid.source_filename = filename
    bid.stated_total = result.stated_total
    if not isinstance(letter_document_id, _Keep):
        bid.letter_document_id = letter_document_id
    if not isinstance(submitted_on, _Keep):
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
    # Ruling R14: a plug on a cell this import now prices goes (as ``system``, audited).
    await session.flush()
    now_priced = {i for i, r in priced.items() if r.rate is not None}
    for plug in await remove_priced_plugs(session, bid.id, now_priced):
        await record_event(
            session,
            user,
            "tender.plug_removed",
            "bid_plug",
            str(plug.id),
            data={**_plug_event(plug), "removed_by": plug.removed_by, "reason": "repriced"},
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


# --- sealed submission ----------------------------------------------------------------------


class DeadlineIn(BaseModel):
    """The submission deadline, with its time zone (a naive time is refused); null clears it."""

    model_config = ConfigDict(extra="forbid")

    deadline: AwareDatetime | None


class LinkIssued(BaseModel):
    """The bidder's new link. ``token`` is shown here only: it is never stored or shown again."""

    bidder_id: uuid.UUID
    token: str
    path: str
    created_at: datetime


class CommercialOpenIn(BaseModel):
    """Why the commercial envelopes open before every technical score is entered (optional)."""

    model_config = ConfigDict(extra="forbid")

    override_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("override_reason")
    @classmethod
    def _reason_has_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("The reason must not be empty.")
        return " ".join(value.split()) if value is not None else None


class CommercialImportView(BaseModel):
    """One bidder's commercial envelope, run through the bid import: its report, or the code
    it was refused with (``no_priced_bid`` when the envelope held no .xlsx or .csv)."""

    bidder_id: uuid.UUID
    filename: str | None
    result: BidImportView | None
    code: str | None
    # The newest PDF of the envelope, filed as a document and linked as the bid's covering
    # letter (null when there was none); ``letter_code`` when it could not be filed.
    letter_document_id: uuid.UUID | None = None
    letter_code: str | None = None


class CommercialOpenView(BaseModel):
    submissions: submission.SubmissionsView
    imports: list[CommercialImportView]


@router.put("/tenders/{tender_id}/submission-deadline")
async def set_submission_deadline(
    tender_id: uuid.UUID, body: DeadlineIn, user: Editors
) -> TenderView:
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        _refuse_if_decided(tender)
        if tender.technical_opened_at is not None:
            raise TenderError("envelopes_opened")
        deadline = body.deadline.astimezone(UTC) if body.deadline is not None else None
        current = tender.submission_deadline
        if deadline is not None and deadline != current and deadline <= submission.now():
            raise TenderError("deadline_past")
        if deadline != current and current is not None:
            received = (
                await session.execute(
                    select(EnvelopeFile.id).where(EnvelopeFile.tender_id == tender_id).limit(1)
                )
            ).first()
            # Once a file is in, the deadline can only move later: an earlier one (or none)
            # would let the envelopes be opened before the time the bidders were given.
            if received is not None and (deadline is None or deadline < current):
                raise TenderError("deadline_locked")
        if deadline != tender.submission_deadline:
            previous = tender.submission_deadline
            tender.submission_deadline = deadline
            await session.flush()
            await record_event(
                session,
                user,
                "tender.submission_deadline_set",
                "tender",
                str(tender_id),
                data={
                    "deadline": deadline.isoformat() if deadline else None,
                    "previous": previous.isoformat() if previous else None,
                },
            )
            await session.refresh(tender)
        return await _tender_view(session, tender)


@router.post("/bidders/{bidder_id}/submission-link", status_code=201)
async def issue_submission_link(
    bidder_id: uuid.UUID, user: Editors, response: Response
) -> LinkIssued:
    response.headers["Cache-Control"] = "no-store"  # the answer carries the token
    async with tenant_session(user.tenant_id) as session:
        bidder = await _bidder_or_404(session, bidder_id)
        tender = await _tender_or_404(session, bidder.tender_id, lock=True)
        _refuse_if_decided(tender)
        if tender.submission_deadline is None:
            raise TenderError("no_deadline")
        if submission.now() >= tender.submission_deadline:
            raise TenderError("submission_closed")
        token, rotated = await submission.issue_link(session, user, bidder)
        link = await submission.active_link(session, bidder_id)
        assert link is not None
        await record_event(
            session,
            user,
            "tender.submission_link",
            "bidder",
            str(bidder_id),
            data={"tender_id": str(tender.id), "rotated": rotated},
        )
        return LinkIssued(
            bidder_id=bidder_id, token=token, path=f"/submit/{token}", created_at=link.created_at
        )


@router.delete("/bidders/{bidder_id}/submission-link", status_code=204)
async def revoke_submission_link(bidder_id: uuid.UUID, user: Editors) -> None:
    async with tenant_session(user.tenant_id) as session:
        bidder = await _bidder_or_404(session, bidder_id)
        _refuse_if_decided(await _tender_or_404(session, bidder.tender_id, lock=True))
        if await submission.revoke_link(session, user, bidder):
            await record_event(
                session,
                user,
                "tender.submission_link_revoked",
                "bidder",
                str(bidder_id),
                data={"tender_id": str(bidder.tender_id)},
            )


@router.get("/tenders/{tender_id}/submissions")
async def get_submissions(tender_id: uuid.UUID, user: Readers) -> submission.SubmissionsView:
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id)
        return await submission.submissions_view(session, tender)


def _check_can_open(tender: Tender, kind: EnvelopeKind) -> datetime:
    """The time of opening; refuses before the deadline or a second opening."""
    at = submission.now()
    if tender.submission_deadline is None:
        raise TenderError("no_deadline")
    if at < tender.submission_deadline:
        raise TenderError("before_deadline")
    opened = tender.technical_opened_at if kind == "technical" else tender.commercial_opened_at
    if opened is not None:
        raise TenderError("already_opened")
    return at


@router.post("/tenders/{tender_id}/envelopes/technical/open")
async def open_technical(tender_id: uuid.UUID, user: Editors) -> submission.SubmissionsView:
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        _refuse_if_decided(tender)
        at = _check_can_open(tender, "technical")
        opened = await submission.mark_opened(session, user, tender, "technical", at)
        await record_event(
            session,
            user,
            "tender.envelopes_opened",
            "tender",
            str(tender_id),
            data={"kind": "technical", "files": opened},
        )
        await session.refresh(tender)
        return await submission.submissions_view(session, tender)


@router.post("/tenders/{tender_id}/envelopes/commercial/open")
async def open_commercial(
    tender_id: uuid.UUID,
    body: CommercialOpenIn,
    user: Editors,
    store: Annotated[ObjectStore, Depends(get_object_store)],
) -> CommercialOpenView:
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        _refuse_if_decided(tender)
        at = _check_can_open(tender, "commercial")
        if tender.technical_opened_at is None:
            raise TenderError("technical_not_opened")
        files = await submission.envelope_files(session, tender_id)
        submitters = {f.bidder_id for f in files}
        bidders = {
            b.id: b
            for b in (
                await session.execute(select(Bidder).where(Bidder.tender_id == tender_id))
            ).scalars()
        }
        missing = sorted(str(b) for b in submitters if bidders[b].technical_score is None)
        if missing and body.override_reason is None:
            raise TenderError("scores_missing")
        priced: dict[uuid.UUID, EnvelopeFile] = {}
        letters: dict[uuid.UUID, EnvelopeFile] = {}
        for f in files:  # oldest first: the latest priced BOQ (and PDF) of each bidder wins
            if f.kind == "commercial":
                (letters if f.content_type == "application/pdf" else priced)[f.bidder_id] = f
        items = await _boq_items(session, tender_id)
        if priced and not items:
            raise TenderError("no_boq")

        opened = await submission.mark_opened(session, user, tender, "commercial", at)
        if missing:
            assert body.override_reason is not None
            tender.commercial_override_reason = body.override_reason
            await session.flush()
            await record_event(
                session,
                user,
                "tender.commercial_override",
                "tender",
                str(tender_id),
                data={"reason": body.override_reason, "missing_scores": missing},
            )
        await record_event(
            session,
            user,
            "tender.envelopes_opened",
            "tender",
            str(tender_id),
            data={"kind": "commercial", "files": opened, "override": bool(missing)},
        )
        zone, _ = await get_work_settings(session, user.tenant_id)
        imports: list[CommercialImportView] = []
        for bidder_id in sorted(submitters, key=lambda b: (bidders[b].created_at, b)):
            priced_file = priced.get(bidder_id)
            if priced_file is None:
                imports.append(
                    CommercialImportView(
                        bidder_id=bidder_id,
                        filename=None,
                        result=None,
                        code="no_priced_bid",
                        # A letter needs a bid to belong to: say why it was not filed.
                        letter_code="no_bid" if bidder_id in letters else None,
                    )
                )
                continue
            data = await store.get(priced_file.storage_key)
            try:
                result = read_priced_bid(data, priced_file.filename, items)
            except TenderImportError as exc:
                imports.append(
                    CommercialImportView(
                        bidder_id=bidder_id,
                        filename=priced_file.filename,
                        result=None,
                        code=exc.code,
                        letter_code="no_bid" if bidder_id in letters else None,
                    )
                )
                continue
            letter_id, letter_code = await _file_letter(
                session, store, user, tender, bidders[bidder_id], letters.get(bidder_id)
            )
            if letter_id is None:  # a letter already linked to the bidder's bid stays linked
                letter_id = (
                    await session.execute(
                        select(Bid.letter_document_id).where(Bid.bidder_id == bidder_id)
                    )
                ).scalar_one_or_none()
            view = await _store_bid(
                session,
                user,
                tender,
                bidder_id,
                items,
                result,
                filename=priced_file.filename,
                letter_document_id=KEEP if letter_id is None else letter_id,
                submitted_on=priced_file.received_at.astimezone(zone).date(),
            )
            imports.append(
                CommercialImportView(
                    bidder_id=bidder_id,
                    filename=priced_file.filename,
                    result=view,
                    code=None,
                    letter_document_id=letter_id,
                    letter_code=letter_code,
                )
            )
        await session.refresh(tender)
        return CommercialOpenView(
            submissions=await submission.submissions_view(session, tender), imports=imports
        )


async def _file_letter(
    session: AsyncSession,
    store: ObjectStore,
    user: CurrentUser,
    tender: Tender,
    bidder: Bidder,
    letter: EnvelopeFile | None,
) -> tuple[uuid.UUID | None, str | None]:
    """File the envelope's PDF as a company document (the covering letter the bid analysis
    reads): (document id, None), the id of the same file already stored, or (None, the intake
    code) when it cannot be filed. (None, None) without a PDF."""
    if letter is None:
        return None, None
    data = await store.get(letter.storage_key)
    title = f"{bidder.name}: covering letter ({tender.title})"[:200]
    try:
        async with session.begin_nested():
            document = await ingest_pdf(session, store, user, title, "tender", data)
    except IntakeError as exc:
        if exc.code == "duplicate" and exc.existing_id is not None:
            return exc.existing_id, None
        return None, exc.code
    await record_event(
        session,
        user,
        "tender.letter_filed",
        "document",
        str(document.id),
        data={"bidder_id": str(bidder.id), "envelope_file_id": str(letter.id)},
    )
    return document.id, None


@router.get("/envelope-files/{file_id}")
async def download_envelope_file(
    file_id: uuid.UUID,
    user: Readers,
    store: Annotated[ObjectStore, Depends(get_object_store)],
) -> Response:
    """An opened envelope's file; 404 while it is sealed, exactly as for a missing one."""
    async with tenant_session(user.tenant_id) as session:
        row = (
            await session.execute(select(EnvelopeFile).where(EnvelopeFile.id == file_id))
        ).scalar_one_or_none()
        if row is None or row.opened_at is None:
            raise HTTPException(status_code=404, detail="File not found.")
        await record_event(
            session,
            user,
            "tender.envelope_downloaded",
            "envelope_file",
            str(file_id),
            data={"kind": row.kind, "bidder_id": str(row.bidder_id)},
        )
        key, content_type, filename = row.storage_key, row.content_type, row.filename
    data = await store.get(key)
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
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
    # The model's explanation of an outlier, beside the rule's figures (``POST
    # /tenders/{id}/explain-outliers``); None until one is made.
    ai_note: str | None
    ai_note_citations: list[dict[str, Any]] | None
    ai_note_at: datetime | None


class FindingPatch(BaseModel):
    """Accept or dismiss a finding; ``open`` reopens it and clears the decision."""

    model_config = ConfigDict(extra="forbid")

    status: FindingStatus


@router.post("/tenders/{tender_id}/levelling/run")
async def run_levelling(tender_id: uuid.UUID, user: Editors) -> LevellingView:
    """Run the rules (``app.tenders.rules``) and replace the rule findings, keeping people's
    decisions on findings that are found again."""
    async with tenant_session(user.tenant_id) as session:
        # Locked first, so an award made meanwhile is seen (rulings R15, R22).
        _refuse_if_decided(await _tender_or_404(session, tender_id, lock=True))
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


# --- plugs ----------------------------------------------------------------------------------


Rate = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4)]


class PlugIn(BaseModel):
    """``rate`` only for a manual plug (with its ``note``): a median or benchmark plug's rate
    is worked out by the server."""

    model_config = ConfigDict(extra="forbid")

    bid_id: uuid.UUID
    boq_item_id: uuid.UUID
    basis: PlugBasis
    rate: Rate | None = None
    note: str | None = Field(default=None, max_length=1000)


def _plug_event(plug: BidPlug) -> dict[str, Any]:
    return {
        "tender_id": str(plug.tender_id),
        "bid_id": str(plug.bid_id),
        "boq_item_id": str(plug.boq_item_id),
        "basis": plug.basis,
        "rate": str(plug.rate),
        "note": plug.note,
    }


@router.post("/tenders/{tender_id}/plugs")
async def create_plug(tender_id: uuid.UUID, body: PlugIn, user: Editors) -> LevellingView:
    """Plug a bid's missing rate (see ``app.tenders.plugs``), run the rules again and answer
    with the levelling table."""
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        _refuse_if_decided(tender)
        try:
            plug = await add_plug(
                session,
                tender,
                bid_id=body.bid_id,
                boq_item_id=body.boq_item_id,
                basis=body.basis,
                rate=body.rate,
                note=body.note,
                user_id=user.user_id,
                medians=await item_medians(session, tender),
            )
        except LookupError as exc:
            what = "Bid" if exc.args == ("bid",) else "BOQ item"
            raise HTTPException(status_code=404, detail=f"{what} not found.") from None
        except PlugError as exc:
            raise TenderError(exc.code) from None
        await record_event(
            session, user, "tender.plug_added", "bid_plug", str(plug.id), data=_plug_event(plug)
        )
        return await run_rules(session, tender_id)


@router.post("/plugs/{plug_id}/remove")
async def remove_plug_route(plug_id: uuid.UUID, user: Editors) -> LevellingView:
    """Mark a plug removed (it is kept), run the rules again and answer with the table."""
    async with tenant_session(user.tenant_id) as session:
        tender_id = (
            await session.execute(select(BidPlug.tender_id).where(BidPlug.id == plug_id))
        ).scalar_one_or_none()
        if tender_id is None:
            raise HTTPException(status_code=404, detail="Plug not found.")
        # The tender first, as a plug or a rules run takes it, then the plug.
        tender = await _tender_or_404(session, tender_id, lock=True)
        _refuse_if_decided(tender)
        plug = (
            await session.execute(select(BidPlug).where(BidPlug.id == plug_id).with_for_update())
        ).scalar_one()
        try:
            await remove_plug(session, plug, user_id=user.user_id)
        except PlugError as exc:
            raise TenderError(exc.code) from None
        await record_event(
            session, user, "tender.plug_removed", "bid_plug", str(plug.id), data=_plug_event(plug)
        )
        return await run_rules(session, tender_id)


@router.get("/tenders/{tender_id}/plugs")
async def list_plugs(tender_id: uuid.UUID, user: Readers) -> list[PlugView]:
    """Every plug of the tender, oldest first, removed ones too."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        found = (
            await session.execute(
                select(BidPlug)
                .where(BidPlug.tender_id == tender_id)
                .order_by(BidPlug.created_at, BidPlug.id)
            )
        ).scalars()
        return [PlugView.model_validate(p) for p in found]


# --- rate library ---------------------------------------------------------------------------


class LibraryItemView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str | None
    description: str
    unit: str | None
    rate: Decimal
    currency: str
    source: str
    source_ref: str | None
    as_of: date | None
    region: str | None
    created_at: datetime


class LibraryUploadView(BaseModel):
    imported: int
    skipped: int
    header_row: int | None
    warnings: list[ImportWarning]


class MatchProposalView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tender_id: uuid.UUID
    boq_item_id: uuid.UUID
    library_item_id: uuid.UUID
    confidence: str
    status: str
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


@upload_router.post("/rate-library/upload")
async def upload_market_rates(
    file: Annotated[UploadFile, File()], user: Editors
) -> LibraryUploadView:
    """Add a market price list (Excel or CSV) to the library; ``source_ref`` is the file name."""
    data, filename = await _read_upload(file)
    async with tenant_session(user.tenant_id) as session:
        today = await _company_today(session, user.tenant_id)
        # Read on the event-loop thread, as the BOQ import (the CSV field limit is process-wide).
        try:
            prices: MarketImport = read_market_rates(data, filename, today=today)
        except LibraryImportError as exc:
            raise TenderError(_LIBRARY_CODES[exc.code]) from None
        if not prices.rows:
            raise TenderError("library_no_rows")
        session.add_all(
            RateLibraryItem(
                tenant_id=user.tenant_id,
                code=row.code,
                description=row.description,
                unit=row.unit,
                rate=row.rate,
                currency=row.currency,
                source="market",
                source_ref=filename,
                as_of=row.as_of,
                region=row.region,
            )
            for row in prices.rows
        )
        await record_event(
            session,
            user,
            "rate_library.uploaded",
            "rate_library",
            filename,
            data={"filename": filename, "imported": len(prices.rows), "skipped": prices.skipped},
        )
    return LibraryUploadView(
        imported=len(prices.rows),
        skipped=prices.skipped,
        header_row=prices.header_row,
        warnings=prices.warnings,
    )


@router.get("/rate-library")
async def list_rate_library(
    user: Readers,
    q: Annotated[str | None, Query(max_length=200)] = None,
    source: LibrarySource | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[LibraryItemView]:
    """The company's library entries, newest price first; ``q`` matches the code or the
    description (ignoring case)."""
    async with tenant_session(user.tenant_id) as session:
        statement = select(RateLibraryItem)
        if source is not None:
            statement = statement.where(RateLibraryItem.source == source)
        term = (q or "").strip()
        if term:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            statement = statement.where(
                or_(
                    RateLibraryItem.code.ilike(pattern, escape="\\"),
                    RateLibraryItem.description.ilike(pattern, escape="\\"),
                )
            )
        found = (
            await session.execute(
                statement.order_by(
                    RateLibraryItem.as_of.desc().nulls_last(),
                    RateLibraryItem.created_at.desc(),
                    RateLibraryItem.code,
                    RateLibraryItem.id,
                ).limit(limit)
            )
        ).scalars()
        return [LibraryItemView.model_validate(entry) for entry in found]


@router.delete("/rate-library/{item_id}", status_code=204)
async def delete_library_item(item_id: uuid.UUID, user: Editors) -> None:
    """Remove a market or AI-estimate entry. Items that had it as their confirmed benchmark
    lose the link, and its match proposals go. History is kept (409 ``history_kept``)."""
    async with tenant_session(user.tenant_id) as session:
        entry = (
            await session.execute(
                select(RateLibraryItem).where(RateLibraryItem.id == item_id).with_for_update()
            )
        ).scalar_one_or_none()
        if entry is None:
            raise HTTPException(status_code=404, detail="Library item not found.")
        if entry.source == "history":
            raise TenderError("history_kept")
        unlinked = await session.execute(
            update(BoqItem).where(BoqItem.library_item_id == item_id).values(library_item_id=None)
        )
        await session.execute(
            delete(TenderMatchProposal).where(TenderMatchProposal.library_item_id == item_id)
        )
        await session.delete(entry)
        await record_event(
            session,
            user,
            "rate_library.deleted",
            "rate_library_item",
            str(item_id),
            data={
                "source": entry.source,
                "source_ref": entry.source_ref,
                "unlinked_items": getattr(unlinked, "rowcount", 0),
            },
        )


async def _decide_proposal(
    proposal_id: uuid.UUID, user: CurrentUser, status: Literal["accepted", "dismissed"]
) -> MatchProposalView:
    """Accepting confirms the library item as the BOQ item's benchmark and dismisses any other
    accepted proposal for that item; dismissing an accepted proposal removes the link again."""
    async with tenant_session(user.tenant_id) as session:
        tender_id = (
            await session.execute(
                select(TenderMatchProposal.tender_id).where(TenderMatchProposal.id == proposal_id)
            )
        ).scalar_one_or_none()
        if tender_id is None:
            raise HTTPException(status_code=404, detail="Match proposal not found.")
        # The tender is locked before the proposal, the same order as every other tender write,
        # and a decided tender's benchmarks are final (rulings R15, R22).
        _refuse_if_decided(await _tender_or_404(session, tender_id, lock=True))
        proposal = (
            await session.execute(
                select(TenderMatchProposal)
                .where(TenderMatchProposal.id == proposal_id)
                .with_for_update()
            )
        ).scalar_one()
        item = (
            await session.execute(
                select(BoqItem).where(BoqItem.id == proposal.boq_item_id).with_for_update()
            )
        ).scalar_one()
        previous = proposal.status
        decided_at = datetime.now(UTC)
        if status == "accepted":
            item.library_item_id = proposal.library_item_id
            # One accepted proposal per item: the one it replaces is dismissed.
            await session.execute(
                update(TenderMatchProposal)
                .where(
                    TenderMatchProposal.boq_item_id == proposal.boq_item_id,
                    TenderMatchProposal.id != proposal.id,
                    TenderMatchProposal.status == "accepted",
                )
                .values(status="dismissed", decided_by=user.user_id, decided_at=decided_at)
            )
        elif previous == "accepted" and item.library_item_id == proposal.library_item_id:
            item.library_item_id = None
        proposal.status = status
        proposal.decided_by = user.user_id
        proposal.decided_at = decided_at
        await session.flush()
        await session.refresh(proposal)
        await record_event(
            session,
            user,
            "tender.match_accepted" if status == "accepted" else "tender.match_dismissed",
            "tender_match_proposal",
            str(proposal_id),
            data={
                "tender_id": str(proposal.tender_id),
                "boq_item_id": str(proposal.boq_item_id),
                "library_item_id": str(proposal.library_item_id),
                "from": previous,
            },
        )
        return MatchProposalView.model_validate(proposal)


class ProposalItemView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    seq: int
    ref: str | None
    description: str
    unit: str | None


class ProposalLibraryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str | None
    description: str
    unit: str | None
    rate: Decimal
    currency: str
    source: str
    source_ref: str | None
    as_of: date | None


class MatchProposalDetail(MatchProposalView):
    """A proposal with the BOQ item it is for and the library entry it proposes."""

    boq_item: ProposalItemView
    library_item: ProposalLibraryView


@router.get("/tenders/{tender_id}/match-proposals")
async def list_match_proposals(
    tender_id: uuid.UUID, user: Readers, status: ProposalStatus | None = None
) -> list[MatchProposalDetail]:
    """The tender's match proposals in BOQ order, each with its item and library entry;
    ``status`` keeps one status (``proposed``: those waiting for a person)."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        statement = (
            select(TenderMatchProposal, BoqItem, RateLibraryItem)
            .join(BoqItem, BoqItem.id == TenderMatchProposal.boq_item_id)
            .join(RateLibraryItem, RateLibraryItem.id == TenderMatchProposal.library_item_id)
            .where(TenderMatchProposal.tender_id == tender_id)
        )
        if status is not None:
            statement = statement.where(TenderMatchProposal.status == status)
        found = await session.execute(
            statement.order_by(BoqItem.seq, TenderMatchProposal.created_at, TenderMatchProposal.id)
        )
        return [
            MatchProposalDetail(
                **MatchProposalView.model_validate(proposal).model_dump(),
                boq_item=ProposalItemView.model_validate(item),
                library_item=ProposalLibraryView.model_validate(entry),
            )
            for proposal, item, entry in found
        ]


@router.post("/match-proposals/{proposal_id}/accept")
async def accept_match_proposal(proposal_id: uuid.UUID, user: Editors) -> MatchProposalView:
    return await _decide_proposal(proposal_id, user, "accepted")


@router.post("/match-proposals/{proposal_id}/dismiss")
async def dismiss_match_proposal(proposal_id: uuid.UUID, user: Editors) -> MatchProposalView:
    return await _decide_proposal(proposal_id, user, "dismissed")


# --- deep-model jobs ------------------------------------------------------------------------


class RunView(BaseModel):
    id: uuid.UUID
    tender_id: uuid.UUID
    bid_id: uuid.UUID | None
    # A PDF extraction's bidder and the document it reads (null for the other kinds).
    bidder_id: uuid.UUID | None
    document_id: uuid.UUID | None
    kind: str
    status: str
    error_code: str | None
    model: str | None
    provider: str | None
    uncited_count: int
    invalid_count: int
    # Findings the checking pass did not support (not stored).
    unverified_count: int
    requested_by: str
    created_at: datetime
    finished_at: datetime | None


class RecommendationDraft(BaseModel):
    run_id: uuid.UUID
    en: str
    ar: str
    model: str | None
    provider: str | None
    drafted_at: datetime | None
    # The stored figures the drafts were written from (``ai_jobs.recommendation_figures``).
    figures: dict[str, Any]


class RecommendationView(BaseModel):
    run: RunView | None  # the latest run, whatever its status
    draft: RecommendationDraft | None  # the latest finished drafts


async def _run_view(session: AsyncSession, run: TenderAiRun) -> RunView:
    status, code = await shown(session, run)
    return RunView(
        id=run.id,
        tender_id=run.tender_id,
        bid_id=run.bid_id,
        bidder_id=run.bidder_id,
        document_id=run.document_id,
        kind=run.kind,
        status=status,
        error_code=code,
        model=run.model,
        provider=run.provider,
        uncited_count=run.uncited_count,
        invalid_count=run.invalid_count,
        unverified_count=run.unverified_count,
        requested_by=run.requested_by,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


async def _queue(
    session: AsyncSession,
    user: CurrentUser,
    tender: Tender,
    kind: RunKind,
    bid_id: uuid.UUID | None = None,
    *,
    bidder_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
) -> RunView:
    try:
        run = await request_run(
            session, user, tender, kind, bid_id, bidder_id=bidder_id, document_id=document_id
        )
    except RunInProgress:
        raise TenderError("run_in_progress") from None
    return await _run_view(session, run)


@router.post("/tenders/{tender_id}/check", status_code=202)
async def run_tender_check(tender_id: uuid.UUID, user: Editors) -> RunView:
    """Queue the deep-model check of the tender's documents and BOQ."""
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        documents = (
            await session.execute(select(func.count()).where(TenderDocument.tender_id == tender_id))
        ).scalar_one()
        if documents == 0:
            raise TenderError("no_documents")
        return await _queue(session, user, tender, "tender_check")


@router.post("/bids/{bid_id}/analyse", status_code=202)
async def run_bid_analysis(bid_id: uuid.UUID, user: Editors) -> RunView:
    """Queue the deep-model reading of the bid's covering letter."""
    async with tenant_session(user.tenant_id) as session:
        bid = (await session.execute(select(Bid).where(Bid.id == bid_id))).scalar_one_or_none()
        if bid is None:
            raise HTTPException(status_code=404, detail="Bid not found.")
        tender = await _tender_or_404(session, bid.tender_id, lock=True)
        if bid.letter_document_id is None:
            raise TenderError("no_letter")
        return await _queue(session, user, tender, "bid_analysis", bid.id)


@router.post("/bids/{bid_id}/risk-check", status_code=202)
async def run_bid_risk_check(bid_id: uuid.UUID, user: Editors) -> RunView:
    """Queue the cross-check of the tender's contract documents against the bid's letter."""
    async with tenant_session(user.tenant_id) as session:
        bid = (await session.execute(select(Bid).where(Bid.id == bid_id))).scalar_one_or_none()
        if bid is None:
            raise HTTPException(status_code=404, detail="Bid not found.")
        tender = await _tender_or_404(session, bid.tender_id, lock=True)
        _refuse_if_decided(tender)
        if bid.letter_document_id is None:
            raise TenderError("no_letter")
        contract = (
            await session.execute(
                select(func.count()).where(
                    TenderDocument.tender_id == tender.id,
                    TenderDocument.role.in_(CONTRACT_ROLES),
                    TenderDocument.document_id != bid.letter_document_id,
                )
            )
        ).scalar_one()
        if contract == 0:
            raise TenderError("no_contract_documents")
        return await _queue(session, user, tender, "bid_risk_check", bid.id)


@router.post("/tenders/{tender_id}/explain-outliers", status_code=202)
async def run_explain_outliers(tender_id: uuid.UUID, user: Editors) -> RunView:
    """Queue the model's explanation of the tender's open outliers (a note on each finding)."""
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        _refuse_if_decided(tender)
        outliers = (
            await session.execute(
                select(func.count()).where(
                    TenderFinding.tender_id == tender_id,
                    TenderFinding.status == "open",
                    TenderFinding.kind.in_(OUTLIER_KINDS),
                )
            )
        ).scalar_one()
        if outliers == 0:
            raise TenderError("no_outliers")
        return await _queue(session, user, tender, "outlier_explain")


@router.post("/tenders/{tender_id}/recommendation", status_code=202)
async def run_recommendation(tender_id: uuid.UUID, user: Editors) -> RunView:
    """Queue the award recommendation draft (EN and AR) from the stored figures."""
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        bids = (
            await session.execute(select(func.count()).where(Bid.tender_id == tender_id))
        ).scalar_one()
        if bids == 0:
            raise TenderError("no_bids")
        return await _queue(session, user, tender, "tender_recommendation")


@router.get("/tenders/{tender_id}/recommendation")
async def get_recommendation(tender_id: uuid.UUID, user: Readers) -> RecommendationView:
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        latest = await latest_run(session, tender_id, "tender_recommendation")
        done = (
            await session.execute(
                select(TenderAiRun)
                .where(
                    TenderAiRun.tender_id == tender_id,
                    TenderAiRun.kind == "tender_recommendation",
                    TenderAiRun.status == "done",
                    TenderAiRun.result.is_not(None),
                )
                .order_by(TenderAiRun.created_at.desc(), TenderAiRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        draft = None
        if done is not None and done.result is not None:
            result = done.result
            drafted = result.get("drafted_at")
            draft = RecommendationDraft(
                run_id=done.id,
                en=result.get("en", ""),
                ar=result.get("ar", ""),
                model=result.get("model"),
                provider=result.get("provider"),
                drafted_at=None if drafted is None else datetime.fromisoformat(drafted),
                figures=result.get("figures", {}),
            )
        return RecommendationView(
            run=None if latest is None else await _run_view(session, latest), draft=draft
        )


class ClarificationDraft(BaseModel):
    run_id: uuid.UUID
    en: str
    ar: str
    model: str | None
    drafted_at: datetime | None


class ClarificationView(BaseModel):
    run: RunView | None  # the latest run for the bid, whatever its status
    draft: ClarificationDraft | None  # the latest finished draft for the bid


@router.post("/bids/{bid_id}/clarifications", status_code=202)
async def run_clarifications(bid_id: uuid.UUID, user: Editors) -> RunView:
    """Queue the clarification questions and negotiation brief (EN and AR) for one bid."""
    async with tenant_session(user.tenant_id) as session:
        bid = (await session.execute(select(Bid).where(Bid.id == bid_id))).scalar_one_or_none()
        if bid is None:
            raise HTTPException(status_code=404, detail="Bid not found.")
        tender = await _tender_or_404(session, bid.tender_id, lock=True)
        _refuse_if_decided(tender)
        return await _queue(session, user, tender, "bid_clarifications", bid.id)


@router.get("/bids/{bid_id}/clarifications")
async def get_clarifications(bid_id: uuid.UUID, user: Readers) -> ClarificationView:
    async with tenant_session(user.tenant_id) as session:
        bid = (await session.execute(select(Bid).where(Bid.id == bid_id))).scalar_one_or_none()
        if bid is None:
            raise HTTPException(status_code=404, detail="Bid not found.")
        latest = await latest_run(session, bid.tender_id, "bid_clarifications", bid.id)
        done = (
            await session.execute(
                select(TenderAiRun)
                .where(
                    TenderAiRun.bid_id == bid.id,
                    TenderAiRun.kind == "bid_clarifications",
                    TenderAiRun.status == "done",
                    TenderAiRun.result.is_not(None),
                )
                .order_by(TenderAiRun.created_at.desc(), TenderAiRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        draft = None
        if done is not None and done.result is not None:
            result = done.result
            drafted = result.get("drafted_at")
            draft = ClarificationDraft(
                run_id=done.id,
                en=result.get("en", ""),
                ar=result.get("ar", ""),
                model=result.get("model"),
                drafted_at=None if drafted is None else datetime.fromisoformat(drafted),
            )
        return ClarificationView(
            run=None if latest is None else await _run_view(session, latest), draft=draft
        )


@router.get("/tenders/{tender_id}/ai-estimate")
async def get_ai_estimate(
    tender_id: uuid.UUID, user: Readers, bid_id: uuid.UUID | None = None
) -> EstimateView:
    """What each AI button would cost, labelled "estimate" (``app.tenders.estimate``); the bid
    kinds only with ``bid_id``."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        if bid_id is not None:
            bid = (
                await session.execute(
                    select(Bid).where(Bid.id == bid_id, Bid.tender_id == tender_id)
                )
            ).scalar_one_or_none()
            if bid is None:
                raise HTTPException(status_code=404, detail="Bid not found.")
        return await tender_estimate(session, user.tenant_id, tender_id, bid_id)


@router.get("/tenders/{tender_id}/ai-runs")
async def list_ai_runs(tender_id: uuid.UUID, user: Readers) -> list[RunView]:
    """The latest run of each kind (for bid analyses of each bid, for PDF extractions of each
    bidder), newest first."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        runs = (
            await session.execute(
                select(TenderAiRun)
                .where(TenderAiRun.tender_id == tender_id)
                .order_by(TenderAiRun.created_at.desc(), TenderAiRun.id.desc())
            )
        ).scalars()
        latest: dict[tuple[str, uuid.UUID | None, uuid.UUID | None], TenderAiRun] = {}
        for run in runs:
            latest.setdefault((run.kind, run.bid_id, run.bidder_id), run)
        return [await _run_view(session, run) for run in latest.values()]


# --- the tender assistant: questions and threads ----------------------------------------------


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, Field(min_length=1, max_length=QUESTION_MAX_LENGTH)]
    # The thread to follow up in; none starts a new thread.
    thread_id: uuid.UUID | None = None

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The question is empty.")
        return value


class AnswerView(BaseModel):
    parts: list[PartView]
    message: str | None = None
    code: str | None = None


class QuestionView(BaseModel):
    id: uuid.UUID
    thread_id: uuid.UUID
    question: str
    language: str  # the answer's: "ar" when the question has Arabic letters, else "en"
    answer: AnswerView | None  # null until the run has answered (or when it failed)
    run: RunView
    asked_by: str
    created_at: datetime


class ThreadView(BaseModel):
    thread_id: uuid.UUID
    first_question: str
    count: int
    last_at: datetime


async def _question_view(session: AsyncSession, row: TenderQuestion) -> QuestionView:
    run = (
        await session.execute(select(TenderAiRun).where(TenderAiRun.id == row.run_id))
    ).scalar_one()
    return QuestionView(
        id=row.id,
        thread_id=row.thread_id,
        question=row.question,
        language=row.language,
        answer=None if not isinstance(row.answer, dict) else AnswerView.model_validate(row.answer),
        run=await _run_view(session, run),
        asked_by=row.asked_by,
        created_at=row.created_at,
    )


MAX_RUNNING_QUESTIONS: Final = 3  # paid answers running at once on one tender


@router.post("/tenders/{tender_id}/questions", status_code=202)
async def ask_question(tender_id: uuid.UUID, body: QuestionIn, user: Readers) -> QuestionView:
    """Ask the tender assistant a question (every reader; asking is a read, so a decided tender
    takes questions too). A follow-up names its ``thread_id``: 404 when the tender has no such
    thread, 409 ``run_in_progress`` while the thread's last question is still being answered."""
    async with tenant_session(user.tenant_id) as session:
        tender = await _tender_or_404(session, tender_id, lock=True)
        thread_id = body.thread_id
        if thread_id is None:
            thread_id = uuid.uuid4()
        else:
            last = (
                await session.execute(
                    select(TenderQuestion)
                    .where(
                        TenderQuestion.tender_id == tender_id,
                        TenderQuestion.thread_id == thread_id,
                    )
                    .order_by(TenderQuestion.created_at.desc(), TenderQuestion.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if last is None:
                raise HTTPException(status_code=404, detail="Thread not found.")
            previous = (
                await session.execute(select(TenderAiRun).where(TenderAiRun.id == last.run_id))
            ).scalar_one()
            if (await shown(session, previous))[0] in RUNNING:
                raise TenderError("run_in_progress")
        running = 0
        for other in (
            await session.execute(
                select(TenderAiRun).where(
                    TenderAiRun.tender_id == tender_id,
                    TenderAiRun.kind == "tender_question",
                    TenderAiRun.status.in_(RUNNING),
                )
            )
        ).scalars():
            if (await shown(session, other))[0] in RUNNING:
                running += 1
        if running >= MAX_RUNNING_QUESTIONS:  # a reader cannot queue unlimited paid answers
            raise TenderError("run_in_progress")
        run = await request_run(session, user, tender, "tender_question", check_running=False)
        row = TenderQuestion(
            id=uuid.uuid4(),
            tenant_id=user.tenant_id,
            tender_id=tender_id,
            thread_id=thread_id,
            question=body.question,
            language=question_language(body.question),
            run_id=run.id,
            asked_by=user.user_id,
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        await record_event(
            session,
            user,
            "tender.question_asked",
            "tender",
            str(tender_id),
            data={
                "question_id": str(row.id),
                "thread_id": str(thread_id),
                "run_id": str(run.id),
                "language": row.language,
            },
        )
        return await _question_view(session, row)


@router.get("/tenders/{tender_id}/questions")
async def list_questions(
    tender_id: uuid.UUID, user: Readers, thread_id: uuid.UUID | None = None
) -> list[QuestionView]:
    """The tender's questions with their answers, oldest first (one thread's with
    ``thread_id``)."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        statement = select(TenderQuestion).where(TenderQuestion.tender_id == tender_id)
        if thread_id is not None:
            statement = statement.where(TenderQuestion.thread_id == thread_id)
        rows = (
            await session.execute(statement.order_by(TenderQuestion.created_at, TenderQuestion.id))
        ).scalars()
        return [await _question_view(session, row) for row in rows]


@router.get("/tenders/{tender_id}/threads")
async def list_threads(tender_id: uuid.UUID, user: Readers) -> list[ThreadView]:
    """The tender's threads, the most recently asked first: each with its first question,
    how many questions it has and when the last was asked."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        rows = await session.execute(
            select(TenderQuestion.thread_id, TenderQuestion.question, TenderQuestion.created_at)
            .where(TenderQuestion.tender_id == tender_id)
            .order_by(TenderQuestion.created_at, TenderQuestion.id)
        )
        threads: dict[uuid.UUID, ThreadView] = {}
        for r in rows:
            thread = threads.get(r.thread_id)
            if thread is None:
                threads[r.thread_id] = ThreadView(
                    thread_id=r.thread_id, first_question=r.question, count=1, last_at=r.created_at
                )
            else:
                thread.count += 1
                thread.last_at = r.created_at
        return sorted(threads.values(), key=lambda t: t.last_at, reverse=True)


# --- priced BOQ from a PDF: the extraction draft -----------------------------------------------


class DraftRowView(BaseModel):
    id: str
    ref: str | None
    description: str
    unit: str | None
    qty: str | None
    rate: str | None
    amount: str | None
    document_id: uuid.UUID
    page: int
    cited_text: str
    # quantity x rate differs from the amount by more than the rules' arithmetic tolerance.
    check: bool


class ExtractionDraftView(BaseModel):
    id: uuid.UUID
    tender_id: uuid.UUID
    bidder_id: uuid.UUID
    run_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    status: str
    rows: list[DraftRowView]
    created_at: datetime
    updated_by: str | None
    updated_at: datetime | None
    confirmed_by: str | None
    confirmed_at: datetime | None
    discarded_by: str | None
    discarded_at: datetime | None


Cell = Annotated[str | None, Field(max_length=200)]
# The documents intake's refusals, as this API's codes ("duplicate" is read, not refused).
_INTAKE_CODES: Final[dict[str, ErrorCode]] = {
    "not_pdf": "not_pdf",
    "too_large": "too_large",
    "too_many_pages": "too_many_pages",
    "duplicate": "document_duplicate",
}


class DraftRowIn(BaseModel):
    id: str = Field(max_length=64)
    ref: Cell = None
    description: str | None = Field(default=None, max_length=2000)
    unit: Cell = None
    qty: Cell = None
    rate: Cell = None
    amount: Cell = None


class DraftPatch(BaseModel):
    """The draft's rows as the reviewer left them: every row kept, by its id, in order. A row
    left out is removed; a row the draft never had is refused (it would have no citation)."""

    rows: list[DraftRowIn] = Field(max_length=MAX_EXTRACT_ROWS)


class ExtractionConfirmed(BaseModel):
    draft: ExtractionDraftView
    import_: BidImportView = Field(serialization_alias="import")


def _row_check(row: dict[str, Any]) -> bool:
    return amount_is_off(
        parse_number(row.get("qty")), parse_number(row.get("rate")), parse_number(row.get("amount"))
    )


async def _draft_view(session: AsyncSession, draft: BidExtractionDraft) -> ExtractionDraftView:
    title = (
        await session.execute(select(Document.title).where(Document.id == draft.document_id))
    ).scalar_one()
    return ExtractionDraftView(
        id=draft.id,
        tender_id=draft.tender_id,
        bidder_id=draft.bidder_id,
        run_id=draft.run_id,
        document_id=draft.document_id,
        document_title=title,
        status=draft.status,
        rows=[DraftRowView(**row, check=_row_check(row)) for row in draft.rows],
        created_at=draft.created_at,
        updated_by=draft.updated_by,
        updated_at=draft.updated_at,
        confirmed_by=draft.confirmed_by,
        confirmed_at=draft.confirmed_at,
        discarded_by=draft.discarded_by,
        discarded_at=draft.discarded_at,
    )


async def _draft_or_404(
    session: AsyncSession, draft_id: uuid.UUID, *, lock: bool = False
) -> BidExtractionDraft:
    statement = select(BidExtractionDraft).where(BidExtractionDraft.id == draft_id)
    draft = (
        await session.execute(statement.with_for_update() if lock else statement)
    ).scalar_one_or_none()
    if draft is None:
        raise HTTPException(status_code=404, detail="Extraction not found.")
    return draft


async def _open_draft(session: AsyncSession, draft_id: uuid.UUID) -> BidExtractionDraft:
    """The draft locked for a change, its tender locked first (the bid import's order); 409
    ``draft_closed`` once it is confirmed or discarded."""
    found = await _draft_or_404(session, draft_id)
    await _tender_or_404(session, found.tender_id, lock=True)
    draft = await _draft_or_404(session, draft_id, lock=True)
    if draft.status != "draft":
        raise TenderError("draft_closed")
    return draft


@upload_router.post("/bidders/{bidder_id}/bid-pdf", status_code=202)
async def upload_bid_pdf(
    bidder_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    user: Editors,
    store: Annotated[ObjectStore, Depends(get_object_store)],
) -> RunView:
    """File the bidder's priced BOQ as a PDF document and queue its extraction; the rows come
    back as a draft for a person to confirm."""
    data, _ = await _read_upload(file)
    async with tenant_session(user.tenant_id) as session:
        bidder = await _bidder_or_404(session, bidder_id)
        tender = await _tender_or_404(session, bidder.tender_id, lock=True)
        _refuse_if_decided(tender)
        if not await _boq_items(session, tender.id):
            raise TenderError("no_boq")
        open_draft = (
            await session.execute(
                select(BidExtractionDraft.id).where(
                    BidExtractionDraft.bidder_id == bidder_id, BidExtractionDraft.status == "draft"
                )
            )
        ).first()
        if open_draft is not None:
            raise TenderError("draft_open")
        previous = await latest_run(session, tender.id, "bid_pdf_extract", bidder_id=bidder_id)
        # Checked before the PDF is filed (``request_run`` checks it again).
        if previous is not None and (await shown(session, previous))[0] in RUNNING:
            raise TenderError("run_in_progress")
        title = f"{bidder.name}: priced BOQ ({tender.title})"[:200]
        try:
            async with session.begin_nested():
                document = await ingest_pdf(session, store, user, title, "tender", data)
        except IntakeError as exc:
            if exc.code != "duplicate" or exc.existing_id is None:
                raise TenderError(_INTAKE_CODES[exc.code]) from None
            # The same PDF is already filed (as a letter, say): read it from there.
            document = (
                await session.execute(select(Document).where(Document.id == exc.existing_id))
            ).scalar_one()
        # A scan without text is accepted: a model that reads page images (verification
        # "native") can read it; the job fails ``no_text_layer`` when the model needs text.
        return await _queue(
            session, user, tender, "bid_pdf_extract", bidder_id=bidder_id, document_id=document.id
        )


@router.get("/tenders/{tender_id}/extraction-drafts")
async def list_extraction_drafts(
    tender_id: uuid.UUID,
    user: Readers,
    status: Annotated[Literal["draft", "confirmed", "discarded"] | None, Query()] = None,
) -> list[ExtractionDraftView]:
    """The tender's extraction drafts, newest first (``status`` filters)."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        statement = select(BidExtractionDraft).where(BidExtractionDraft.tender_id == tender_id)
        if status is not None:
            statement = statement.where(BidExtractionDraft.status == status)
        drafts = (
            await session.execute(
                statement.order_by(
                    BidExtractionDraft.created_at.desc(), BidExtractionDraft.id.desc()
                )
            )
        ).scalars()
        return [await _draft_view(session, d) for d in list(drafts)]


@router.get("/extraction-drafts/{draft_id}")
async def get_extraction_draft(draft_id: uuid.UUID, user: Readers) -> ExtractionDraftView:
    async with tenant_session(user.tenant_id) as session:
        return await _draft_view(session, await _draft_or_404(session, draft_id))


@router.patch("/extraction-drafts/{draft_id}")
async def edit_extraction_draft(
    draft_id: uuid.UUID, body: DraftPatch, user: Editors
) -> ExtractionDraftView:
    """Save the reviewer's rows: values edited, rows removed or reordered. Each row keeps its
    page citation."""
    async with tenant_session(user.tenant_id) as session:
        draft = await _open_draft(session, draft_id)
        stored = {row["id"]: row for row in draft.rows}
        ids = [row.id for row in body.rows]
        if len(set(ids)) != len(ids) or not set(ids) <= stored.keys():
            raise TenderError("unknown_row")
        rows: list[dict[str, Any]] = []
        changed = 0
        for given in body.rows:
            old = stored[given.id]
            values = {
                key: (v.strip() or None) if isinstance(v := getattr(given, key), str) else v
                for key in ROW_KEYS
            }
            if values["description"] is None:
                raise TenderError("empty_description")
            changed += any(values[key] != old.get(key) for key in ROW_KEYS)
            rows.append({**old, **values})
        draft.rows = rows
        draft.updated_by, draft.updated_at = user.user_id, datetime.now(UTC)
        await session.flush()
        await record_event(
            session,
            user,
            "tender.extraction_edited",
            "extraction_draft",
            str(draft.id),
            data={"rows": len(rows), "removed": len(stored) - len(rows), "changed": changed},
        )
        return await _draft_view(session, draft)


@router.post("/extraction-drafts/{draft_id}/confirm")
async def confirm_extraction_draft(draft_id: uuid.UUID, user: Editors) -> ExtractionConfirmed:
    """Import the reviewed rows as the bidder's bid, through the bid import (replacing its
    earlier bid as a spreadsheet import would). The bid keeps its covering letter and date.
    422 ``no_items`` when the rows hold no item (headings and totals only)."""
    async with tenant_session(user.tenant_id) as session:
        draft = await _open_draft(session, draft_id)  # its tender is locked first
        tender = await _tender_or_404(session, draft.tender_id)
        _refuse_if_decided(tender)
        items = await _boq_items(session, tender.id)
        if not items:
            raise TenderError("no_boq")
        result = read_priced_rows(draft.rows, items)
        if not result.rates and not result.unmatched_rows:  # headings and totals only
            raise TenderError("no_items")
        title = (
            await session.execute(select(Document.title).where(Document.id == draft.document_id))
        ).scalar_one()
        view = await _store_bid(
            session,
            user,
            tender,
            draft.bidder_id,
            items,
            result,
            # Who confirmed is in the draft and the audit, never in the file name (R17).
            filename=f"{title} (AI extraction, confirmed)",
        )
        draft.status = "confirmed"
        draft.confirmed_by, draft.confirmed_at = user.user_id, datetime.now(UTC)
        await session.flush()
        await record_event(
            session,
            user,
            "tender.extraction_confirmed",
            "extraction_draft",
            str(draft.id),
            data={
                "bid_id": str(view.bid_id),
                "bidder_id": str(draft.bidder_id),
                "run_id": str(draft.run_id),
                "document_id": str(draft.document_id),
                "rows": len(draft.rows),
                "matched": view.matched,
            },
        )
        return ExtractionConfirmed(draft=await _draft_view(session, draft), import_=view)


@router.post("/extraction-drafts/{draft_id}/discard")
async def discard_extraction_draft(draft_id: uuid.UUID, user: Editors) -> ExtractionDraftView:
    """Drop the extraction: nothing is imported. The PDF stays filed as a document."""
    async with tenant_session(user.tenant_id) as session:
        draft = await _open_draft(session, draft_id)
        draft.status = "discarded"
        draft.discarded_by, draft.discarded_at = user.user_id, datetime.now(UTC)
        await session.flush()
        await record_event(
            session,
            user,
            "tender.extraction_discarded",
            "extraction_draft",
            str(draft.id),
            data={"bidder_id": str(draft.bidder_id), "run_id": str(draft.run_id)},
        )
        return await _draft_view(session, draft)


router.include_router(upload_router)
