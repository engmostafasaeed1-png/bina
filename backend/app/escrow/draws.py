"""Draws against an escrow account: the suggested amount, creating, changing and copying a draw.

Every function runs in the caller's tenant session and takes the escrow account's row lock first,
so a stage's release cannot change while a draw for it is being created. Money in audit events
is written as strings and carries no personal data.
"""

import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final, cast

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.escrow import setup
from app.escrow.errors import EscrowError
from app.escrow.models import (
    EscrowAccount,
    EscrowCertificate,
    EscrowDraw,
    EscrowDrawCertificate,
    EscrowDrawEvidence,
    EscrowFile,
    EscrowStage,
)
from app.escrow.money import has_payments, money
from app.escrow.progress import expected_progress
from app.escrow.schemas import (
    Bilingual,
    DrawChange,
    DrawIn,
    DrawStatus,
    DrawSummary,
    DrawView,
    EvidenceIn,
)
from app.escrow.warnings import RIYADH, stage_expected_pct
from app.projects.models import Contract, ContractDocument, Letter

_ZERO: Final = Decimal(0)
_MONEY: Final = Decimal("0.0001")
_ONE_LIVE_INDEX: Final = "escrow_draws_one_live_per_stage"
TRANSITIONS: Final[dict[str, tuple[str, ...]]] = {
    "draft": ("submitted",),
    "submitted": ("approved", "rejected"),
    "approved": ("paid",),
    "rejected": (),
    "paid": (),
}


def suggested_amount(
    stage: EscrowStage, collected: Decimal | None, released_before: Decimal
) -> Decimal | None:
    """What the stage releases now: the fixed amount, or its cumulative share of what has been
    collected less what was released before (never below 0); ``None`` without a collected figure.
    """
    if stage.release_kind == "fixed_amount":
        return stage.release_amount
    if collected is None or stage.release_share_pct is None:
        return None
    owed = collected * stage.release_share_pct / 100 - released_before
    return max(_ZERO, owed).quantize(_MONEY, rounding=ROUND_HALF_EVEN)


async def released_before(
    session: AsyncSession, account_id: uuid.UUID, exclude: uuid.UUID | None = None
) -> Decimal:
    """What the account's other draws have released: ``amount_paid`` of the paid ones plus the
    ``requested_amount`` of the approved ones."""
    query = select(EscrowDraw.status, EscrowDraw.amount_paid, EscrowDraw.requested_amount).where(
        EscrowDraw.account_id == account_id, EscrowDraw.status.in_(("paid", "approved"))
    )
    if exclude is not None:
        query = query.where(EscrowDraw.id != exclude)
    total = _ZERO
    for status, paid, requested in await session.execute(query):
        total += (paid or _ZERO) if status == "paid" else requested
    return total


async def has_live_draw(session: AsyncSession, stage_id: uuid.UUID) -> bool:
    """Whether the stage has a draw that is not rejected."""
    return (
        await session.execute(
            select(EscrowDraw.id)
            .where(EscrowDraw.stage_id == stage_id, EscrowDraw.status != "rejected")
            .limit(1)
        )
    ).first() is not None


def _audit_money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(_MONEY))


def _num(value: Decimal) -> str:
    q = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    return f"{q:,.0f}" if q == q.to_integral_value() else f"{q:,.2f}"


def explain_suggestion(
    stage: EscrowStage,
    collected: Decimal | None,
    released: Decimal,
    suggested: Decimal | None,
) -> Bilingual:
    """The suggestion with the formula behind it, in English and Arabic."""
    if stage.release_kind == "fixed_amount" and stage.release_amount is not None:
        amount = _num(stage.release_amount)
        return Bilingual(
            en=f"The stage's fixed amount: SAR {amount}.",
            ar=f"المبلغ الثابت للمرحلة: {amount} ر.س.",
        )
    share = format((stage.release_share_pct or _ZERO).normalize(), "f")
    if collected is None or suggested is None:
        return Bilingual(
            en=(
                "Enter the collected amount to get a suggestion: "
                f"{share}% of the collected amount, less what was released before."
            ),
            ar=(
                "أدخل المبلغ المحصّل للحصول على اقتراح: "
                f"{share}% من المبلغ المحصّل، مطروحاً منه ما صُرف سابقاً."
            ),
        )
    c, r, s = _num(collected), _num(released), _num(suggested)
    return Bilingual(
        en=f"{share}% × SAR {c} − SAR {r} released before = SAR {s}",
        ar=f"{share}% × {c} ر.س − {r} ر.س مصروف سابقاً = {s} ر.س",
    )


async def load_draw(session: AsyncSession, draw_id: uuid.UUID) -> tuple[EscrowDraw, EscrowAccount]:
    """The draw and its account; 404 ``draw_not_found``, or ``escrow_not_available`` when the
    company is not the project's employer."""
    draw = (
        await session.execute(select(EscrowDraw).where(EscrowDraw.id == draw_id))
    ).scalar_one_or_none()
    if draw is None:
        raise EscrowError(404, "draw_not_found")
    account = (
        await session.execute(select(EscrowAccount).where(EscrowAccount.id == draw.account_id))
    ).scalar_one()
    await setup.employer_project(session, account.project_id)
    return draw, account


async def _check_references(
    session: AsyncSession,
    account: EscrowAccount,
    certificate_ids: list[uuid.UUID],
    evidence: list[EvidenceIn],
) -> None:
    """422 ``unknown_certificate`` / ``unknown_file`` / ``unknown_document`` for a reference
    that is not the account's certificate, or the project's escrow file or document."""
    if certificate_ids:
        found = set(
            (
                await session.execute(
                    select(EscrowCertificate.id).where(
                        EscrowCertificate.account_id == account.id,
                        EscrowCertificate.id.in_(certificate_ids),
                    )
                )
            ).scalars()
        )
        if found != set(certificate_ids):
            raise EscrowError(422, "unknown_certificate")
    files = {e.file_id for e in evidence if e.file_id is not None}
    if files:
        found = set(
            (
                await session.execute(
                    select(EscrowFile.id).where(
                        EscrowFile.project_id == account.project_id, EscrowFile.id.in_(files)
                    )
                )
            ).scalars()
        )
        if found != files:
            raise EscrowError(422, "unknown_file")
    documents = {e.document_id for e in evidence if e.document_id is not None}
    if documents:
        by_contract = select(ContractDocument.document_id).join(
            Contract,
            (Contract.tenant_id == ContractDocument.tenant_id)
            & (Contract.id == ContractDocument.contract_id),
        )
        found = set(
            (
                await session.execute(
                    by_contract.where(
                        Contract.project_id == account.project_id,
                        ContractDocument.document_id.in_(documents),
                    ).union(
                        select(Letter.document_id).where(
                            Letter.project_id == account.project_id,
                            Letter.document_id.in_(documents),
                        )
                    )
                )
            ).scalars()
        )
        if found != documents:
            raise EscrowError(422, "unknown_document")


async def _replace_links(
    session: AsyncSession,
    user: CurrentUser,
    draw: EscrowDraw,
    certificate_ids: list[uuid.UUID] | None,
    evidence: list[EvidenceIn] | None,
) -> None:
    """Replace the draw's certificates and/or evidence (``None`` leaves them as they are)."""
    if certificate_ids is not None:
        await session.execute(
            delete(EscrowDrawCertificate).where(EscrowDrawCertificate.draw_id == draw.id)
        )
        for certificate_id in dict.fromkeys(certificate_ids):
            session.add(
                EscrowDrawCertificate(
                    tenant_id=user.tenant_id, draw_id=draw.id, certificate_id=certificate_id
                )
            )
    if evidence is not None:
        await session.execute(
            delete(EscrowDrawEvidence).where(EscrowDrawEvidence.draw_id == draw.id)
        )
        for item in evidence:
            session.add(
                EscrowDrawEvidence(
                    tenant_id=user.tenant_id,
                    draw_id=draw.id,
                    file_id=item.file_id,
                    document_id=item.document_id,
                )
            )
    await session.flush()


async def _insert_draft(
    session: AsyncSession,
    user: CurrentUser,
    account: EscrowAccount,
    stage: EscrowStage,
    body: DrawIn,
    action: str,
    audit_extra: dict[str, str],
) -> EscrowDraw:
    if await has_live_draw(session, stage.id):
        raise EscrowError(409, "stage_has_draw")
    await _check_references(session, account, body.certificate_ids, body.evidence)
    released = await released_before(session, account.id)
    expected = await expected_progress(session, account)
    collected, collected_as_of = body.collected_to_date, body.collected_as_of
    if collected is None and await has_payments(session, account.id):
        # step 2: what the buyers' payments say was collected, as of today (Riyadh)
        today = datetime.now(RIYADH).date()
        collected, collected_as_of = (await money(session, account, today)).collected, today
    suggestion = suggested_amount(stage, collected, released)
    requested = body.requested_amount if body.requested_amount is not None else suggestion
    if requested is None:
        raise EscrowError(422, "amount_needed")
    draw = EscrowDraw(
        tenant_id=user.tenant_id,
        account_id=account.id,
        stage_id=stage.id,
        status="draft",
        collected_to_date=collected,
        collected_as_of=collected_as_of,
        suggested_amount=suggestion,
        released_before=released,
        requested_amount=requested,
        expected_pct=stage_expected_pct(expected, stage),
        schedule_update_id=expected.update_id,
        created_by=user.user_id,
    )
    session.add(draw)
    try:
        await session.flush()
    except IntegrityError as exc:
        if _ONE_LIVE_INDEX in str(exc.orig):
            raise EscrowError(409, "stage_has_draw") from exc
        raise
    await _replace_links(session, user, draw, body.certificate_ids, body.evidence)
    await record_event(
        session,
        user,
        action,
        "escrow_draw",
        str(draw.id),
        data={
            "stage_id": str(stage.id),
            "requested_amount": _audit_money(requested),
            "suggested_amount": _audit_money(suggestion),
            **audit_extra,
        },
    )
    return draw


async def _stage(session: AsyncSession, account: EscrowAccount, stage_id: uuid.UUID) -> EscrowStage:
    stage = (
        await session.execute(
            select(EscrowStage).where(
                EscrowStage.id == stage_id, EscrowStage.account_id == account.id
            )
        )
    ).scalar_one_or_none()
    if stage is None:
        raise EscrowError(422, "unknown_stage")
    return stage


async def create_draw(
    session: AsyncSession, user: CurrentUser, account: EscrowAccount, body: DrawIn
) -> EscrowDraw:
    """A new draft draw for a stage; freezes the stage's expected progress and the schedule
    update it came from, and the suggested amount (the request defaults to it).

    409 ``stage_has_draw`` when the stage already has a draw that is not rejected.
    """
    await setup.lock_account(session, account.id)
    stage = await _stage(session, account, body.stage_id)
    return await _insert_draft(session, user, account, stage, body, "escrow.draw_created", {})


async def copy_draw(session: AsyncSession, user: CurrentUser, draw_id: uuid.UUID) -> EscrowDraw:
    """A new draft for the stage of a rejected draw, with its amounts, certificates and evidence
    (409 ``bad_transition`` for any other draw)."""
    source, account = await load_draw(session, draw_id)
    await setup.lock_account(session, account.id)
    await session.refresh(source)
    if source.status != "rejected":
        raise EscrowError(409, "bad_transition")
    stage = await _stage(session, account, source.stage_id)
    certificates, evidence = await _links(session, source.id)
    body = DrawIn(
        stage_id=source.stage_id,
        requested_amount=source.requested_amount,
        collected_to_date=source.collected_to_date,
        collected_as_of=source.collected_as_of,
        certificate_ids=certificates,
        evidence=evidence,
    )
    return await _insert_draft(
        session, user, account, stage, body, "escrow.draw_copied", {"source_id": str(source.id)}
    )


async def change_draw(
    session: AsyncSession, user: CurrentUser, draw_id: uuid.UUID, body: DrawChange
) -> EscrowDraw:
    """Move a draw along (draft to submitted, submitted to approved or rejected, approved to
    paid) and/or edit it. Amounts, certificates, evidence and the report text change only in
    ``draft`` (409 ``draw_locked``); the decision note any time; ``paid`` needs ``amount_paid``
    (422)."""
    if not body.model_fields_set:
        raise EscrowError(422, "nothing_to_change")
    draw, account = await load_draw(session, draw_id)
    await setup.lock_account(session, account.id)
    await session.refresh(draw)

    edits = (
        body.requested_amount,
        body.collected_to_date,
        body.collected_as_of,
        body.certificate_ids,
        body.evidence,
        body.report_text_en,
        body.report_text_ar,
    )
    if draw.status != "draft" and any(e is not None for e in edits):
        raise EscrowError(409, "draw_locked")
    if body.status is not None and body.status not in TRANSITIONS[draw.status]:
        raise EscrowError(409, "bad_transition")
    if body.amount_paid is not None and body.status != "paid":
        raise EscrowError(422, "amount_paid_unexpected")
    if body.status == "paid" and body.amount_paid is None:
        raise EscrowError(422, "amount_paid_needed")
    if body.certificate_ids is not None or body.evidence is not None:
        await _check_references(session, account, body.certificate_ids or [], body.evidence or [])

    before = draw.status
    now = datetime.now(UTC)
    if body.requested_amount is not None:
        draw.requested_amount = body.requested_amount
    collected_change: dict[str, str | None] = {}
    if body.collected_to_date is not None or body.collected_as_of is not None:
        # a draft's collected figure is corrected: its suggestion is worked out again, with what
        # the other draws have released now (the request stays the user's own)
        if body.collected_to_date is not None:
            draw.collected_to_date = body.collected_to_date
        if body.collected_as_of is not None:
            draw.collected_as_of = body.collected_as_of
        stage = await _stage(session, account, draw.stage_id)
        draw.released_before = await released_before(session, account.id, exclude=draw.id)
        draw.suggested_amount = suggested_amount(
            stage, draw.collected_to_date, draw.released_before
        )
        collected_change = {
            "collected_to_date": _audit_money(draw.collected_to_date),
            "suggested_amount": _audit_money(draw.suggested_amount),
        }
    if body.decision_note is not None:
        draw.decision_note = body.decision_note
    # An edit of the report text keeps ``report_source`` as it was (template or ai).
    if body.report_text_en is not None:
        draw.report_text_en = body.report_text_en
    if body.report_text_ar is not None:
        draw.report_text_ar = body.report_text_ar
    if body.status is not None:
        draw.status = body.status
        setattr(draw, f"{body.status}_at", now)
        if body.status == "paid":
            draw.amount_paid = body.amount_paid
    draw.updated_at = now
    await session.flush()
    await _replace_links(session, user, draw, body.certificate_ids, body.evidence)
    await record_event(
        session,
        user,
        "escrow.draw_changed",
        "escrow_draw",
        str(draw.id),
        data={
            "from": before,
            "to": draw.status,
            "requested_amount": _audit_money(draw.requested_amount),
            "amount_paid": _audit_money(draw.amount_paid),
            **collected_change,
        },
    )
    return draw


async def delete_draw(session: AsyncSession, user: CurrentUser, draw_id: uuid.UUID) -> None:
    """Delete a draft draw with its certificate and evidence links (the files stay), so its
    stage is free again. 409 ``draw_not_draft`` for any other draw."""
    draw, account = await load_draw(session, draw_id)
    await setup.lock_account(session, account.id)
    await session.refresh(draw)
    if draw.status != "draft":
        raise EscrowError(409, "draw_not_draft")
    await session.execute(
        delete(EscrowDrawCertificate).where(EscrowDrawCertificate.draw_id == draw.id)
    )
    await session.execute(delete(EscrowDrawEvidence).where(EscrowDrawEvidence.draw_id == draw.id))
    await session.execute(delete(EscrowDraw).where(EscrowDraw.id == draw.id))
    await record_event(
        session,
        user,
        "escrow.draw_deleted",
        "escrow_draw",
        str(draw.id),
        data={
            "stage_id": str(draw.stage_id),
            "requested_amount": _audit_money(draw.requested_amount),
        },
    )


async def _links(
    session: AsyncSession, draw_id: uuid.UUID
) -> tuple[list[uuid.UUID], list[EvidenceIn]]:
    certificates = list(
        (
            await session.execute(
                select(EscrowDrawCertificate.certificate_id)
                .where(EscrowDrawCertificate.draw_id == draw_id)
                .order_by(EscrowDrawCertificate.created_at, EscrowDrawCertificate.certificate_id)
            )
        ).scalars()
    )
    evidence = [
        EvidenceIn(file_id=r.file_id, document_id=r.document_id)
        for r in await session.execute(
            select(EscrowDrawEvidence.file_id, EscrowDrawEvidence.document_id)
            .where(EscrowDrawEvidence.draw_id == draw_id)
            .order_by(EscrowDrawEvidence.created_at, EscrowDrawEvidence.id)
        )
    ]
    return certificates, evidence


async def draw_view(session: AsyncSession, draw: EscrowDraw) -> DrawView:
    stage = (
        await session.execute(select(EscrowStage).where(EscrowStage.id == draw.stage_id))
    ).scalar_one()
    # the figure the suggestion was computed with; live only for a draw that predates the column
    released = draw.released_before
    if released is None:
        released = await released_before(session, draw.account_id, exclude=draw.id)
    certificates, evidence = await _links(session, draw.id)
    return DrawView(
        id=draw.id,
        stage_id=draw.stage_id,
        stage_name=stage.name,
        status=cast(DrawStatus, draw.status),
        requested_amount=draw.requested_amount,
        suggested_amount=draw.suggested_amount,
        amount_paid=draw.amount_paid,
        expected_pct=draw.expected_pct,
        created_at=draw.created_at,
        submitted_at=draw.submitted_at,
        collected_to_date=draw.collected_to_date,
        collected_as_of=draw.collected_as_of,
        schedule_update_id=draw.schedule_update_id,
        decision_note=draw.decision_note,
        approved_at=draw.approved_at,
        rejected_at=draw.rejected_at,
        paid_at=draw.paid_at,
        certificate_ids=certificates,
        evidence=evidence,
        suggestion_explained=explain_suggestion(
            stage, draw.collected_to_date, released, draw.suggested_amount
        ),
        report_text_en=draw.report_text_en,
        report_text_ar=draw.report_text_ar,
        report_source=draw.report_source,
    )


async def draw_summaries(session: AsyncSession, account_id: uuid.UUID) -> list[DrawSummary]:
    rows = await session.execute(
        select(EscrowDraw, EscrowStage.name)
        .join(EscrowStage, EscrowStage.id == EscrowDraw.stage_id)
        .where(EscrowDraw.account_id == account_id)
        .order_by(EscrowStage.position, EscrowDraw.created_at)
    )
    return [
        DrawSummary(
            id=d.id,
            stage_id=d.stage_id,
            stage_name=name,
            status=cast(DrawStatus, d.status),
            requested_amount=d.requested_amount,
            suggested_amount=d.suggested_amount,
            amount_paid=d.amount_paid,
            expected_pct=d.expected_pct,
            created_at=d.created_at,
            submitted_at=d.submitted_at,
        )
        for d, name in rows
    ]
