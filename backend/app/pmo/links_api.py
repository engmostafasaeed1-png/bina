"""The links API: the project's links, confirm, reject (the unlink), a manual link, propose.

No licence guard here: ``app.pmo.api.router`` includes this router and holds the one
``module_guard("pmo")``. Reading needs ``CAN_READ``; every change needs ``CAN_UPLOAD``.
"""

import uuid
from collections.abc import Iterable
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo.links import proposal_state, request_proposals
from app.pmo.models import (
    Confidence,
    CostElement,
    LinkBasis,
    LinkKind,
    LinkStatus,
    MailItem,
    PmoLink,
    UnifierRecord,
)
from app.pmo.reasons import LinkErrorCode, LinkWarningCode, PmoError, RequestErrorCode
from app.pmo.settings import ensure_project
from app.roles import CAN_READ, CAN_UPLOAD, require_roles

LIST_LIMIT = 500
MAX_IDS = 5000
MAX_REASON = 500

links_router = APIRouter(tags=["pmo"])

EndType = Literal["activity", "cost_element", "mail", "unifier_record"]
# the columns each kind joins, left then right, and what each end is
ENDS: dict[str, tuple[tuple[str, EndType], tuple[str, EndType]]] = {
    "activity_cost_element": (("activity_code", "activity"), ("cost_element_id", "cost_element")),
    "mail_unifier": (("mail_id", "mail"), ("unifier_record_id", "unifier_record")),
    "unifier_cost_element": (
        ("unifier_record_id", "unifier_record"),
        ("cost_element_id", "cost_element"),
    ),
}
END_COLUMNS = ("activity_code", "cost_element_id", "mail_id", "unifier_record_id")


class LinkEnd(BaseModel):
    type: EndType
    id: str  # the activity code for an activity, else the record id
    label: str


class LinkItem(BaseModel):
    id: uuid.UUID
    kind: LinkKind
    status: LinkStatus
    basis: LinkBasis
    confidence: Confidence
    reason: str | None
    left: LinkEnd
    right: LinkEnd


class LinkPage(BaseModel):
    items: list[LinkItem]
    total: int
    proposing: bool
    ai_unavailable: bool
    # why, when the company may not use the AI: "no_ai_key", "ai_off" or "spend_cap_reached"
    ai_error: LinkErrorCode | None
    # "ai_budget_reached" when the last finished run stopped its AI step at the call limit
    ai_warning: LinkWarningCode | None
    ai_pairs_not_sent: int | None  # candidate pairs that run did not send


class LinkIn(BaseModel):
    """A manual link: ``kind`` and exactly the two ends that kind joins."""

    kind: LinkKind
    activity_code: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    cost_element_id: uuid.UUID | None = None
    mail_id: uuid.UUID | None = None
    unifier_record_id: uuid.UUID | None = None


class IdsIn(BaseModel):
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_IDS)]


class RejectIn(IdsIn):
    reason: str | None = None  # required; checked by hand to answer reject_reason_required


class Confirmed(BaseModel):
    confirmed: int
    ignored: int


class Rejected(BaseModel):
    rejected: int
    ignored: int


class Proposing(BaseModel):
    proposing: bool


def _label(code: str, name: str | None) -> str:
    return f"{code} — {name}" if name else code


async def _labels(
    session: AsyncSession, project_id: uuid.UUID, links: list[PmoLink]
) -> dict[tuple[EndType, str], str]:
    """The label of every end of ``links``: ``code — name`` (number — subject or title)."""
    wanted: dict[EndType, set[Any]] = {
        "activity": set(),
        "cost_element": set(),
        "mail": set(),
        "unifier_record": set(),
    }
    for link in links:
        for column, end_type in ENDS[link.kind]:
            wanted[end_type].add(getattr(link, column))
    labels: dict[tuple[EndType, str], str] = {}
    if wanted["activity"]:
        # an activity is named as the latest update that holds its code names it
        found = await session.execute(
            text(
                "select distinct on (a.code) a.code, a.name from schedule_activities a "
                "join schedule_updates u on u.id = a.update_id "
                "where u.project_id = :p and a.code = any(:codes) "
                "order by a.code, u.data_date desc"
            ),
            {"p": project_id, "codes": sorted(wanted["activity"])},
        )
        labels |= {("activity", r.code): _label(r.code, r.name) for r in found}
    named: tuple[tuple[EndType, Any], ...] = (
        ("cost_element", select(CostElement.id, CostElement.code, CostElement.name)),
        ("mail", select(MailItem.id, MailItem.mail_number, MailItem.subject)),
        (
            "unifier_record",
            select(UnifierRecord.id, UnifierRecord.record_number, UnifierRecord.title),
        ),
    )
    for end_type, query in named:
        if ids := wanted[end_type]:
            rows = await session.execute(query.where(query.selected_columns[0].in_(ids)))
            labels |= {(end_type, str(i)): _label(code, name) for i, code, name in rows}
    return labels


async def link_items(
    session: AsyncSession, project_id: uuid.UUID, links: Iterable[PmoLink]
) -> list[LinkItem]:
    """``links`` as the API shows them, each end with its type, id and label."""
    rows = list(links)
    labels = await _labels(session, project_id, rows)
    items = []
    for link in rows:
        ends = []
        for column, end_type in ENDS[link.kind]:
            end_id = str(getattr(link, column))
            ends.append(
                LinkEnd(type=end_type, id=end_id, label=labels.get((end_type, end_id), end_id))
            )
        items.append(
            LinkItem(
                id=link.id,
                kind=link.kind,
                status=link.status,
                basis=link.basis,
                confidence=link.confidence,
                reason=link.reason,
                left=ends[0],
                right=ends[1],
            )
        )
    return items


@links_router.get("/projects/{project_id}/pmo/links")
async def list_links(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    status: LinkStatus | None = None,
    kind: LinkKind | None = None,
    limit: Annotated[int, Query(ge=1, le=LIST_LIMIT)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LinkPage:
    """The project's links, the strongest proposals first. ``proposing`` is true while a
    proposal job is queued or running; ``ai_unavailable`` while the latest one failed, with
    ``ai_error`` when the company may not use the AI;
    ``ai_warning`` is ``ai_budget_reached`` when the last finished one stopped its AI step at
    the call limit, with ``ai_pairs_not_sent``."""
    where = [PmoLink.project_id == project_id]
    if status:
        where.append(PmoLink.status == status)
    if kind:
        where.append(PmoLink.kind == kind)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        total = (
            await session.execute(select(func.count()).select_from(PmoLink).where(*where))
        ).scalar_one()
        strength = func.array_position(
            text("array['high','medium','low']::text[]"), PmoLink.confidence
        )
        found = await session.execute(
            select(PmoLink)
            .where(*where)
            .order_by(PmoLink.kind, strength, PmoLink.proposed_at.desc(), PmoLink.id)
            .limit(limit)
            .offset(offset)
        )
        items = await link_items(session, project_id, found.scalars())
        state = await proposal_state(session, project_id)
    return LinkPage(
        items=items,
        total=int(total),
        proposing=state.proposing,
        ai_unavailable=state.ai_unavailable,
        ai_error=state.ai_error,
        ai_warning=state.ai_warning,
        ai_pairs_not_sent=state.ai_pairs_not_sent,
    )


async def _check_ends(session: AsyncSession, project_id: uuid.UUID, body: LinkIn) -> None:
    """422 unless the ends are exactly the kind's two and each is a record of the project."""
    joined = {column for column, _ in ENDS[body.kind]}
    if any((getattr(body, c) is not None) != (c in joined) for c in END_COLUMNS):
        raise PmoError(422, "invalid_link")
    if body.activity_code is not None:
        known = (
            await session.execute(
                text(
                    "select 1 from schedule_activities a join schedule_updates u "
                    "on u.id = a.update_id where u.project_id = :p and a.code = :c limit 1"
                ),
                {"p": project_id, "c": body.activity_code},
            )
        ).scalar_one_or_none()
        if known is None:
            raise PmoError(422, "unknown_activity")
    records: tuple[tuple[uuid.UUID | None, Any, RequestErrorCode], ...] = (
        (
            body.cost_element_id,
            select(CostElement.id).where(CostElement.project_id == project_id),
            "cost_element_not_found",
        ),
        (
            body.mail_id,
            select(MailItem.id).where(MailItem.project_id == project_id),
            "mail_not_found",
        ),
        (
            body.unifier_record_id,
            select(UnifierRecord.id).where(UnifierRecord.project_id == project_id),
            "record_not_found",
        ),
    )
    for value, query, code in records:
        if value is None:
            continue
        found = await session.execute(query.where(query.selected_columns[0] == value))
        if found.scalar_one_or_none() is None:
            raise PmoError(422, code)


@links_router.post("/projects/{project_id}/pmo/links", status_code=201)
async def create_link(
    project_id: uuid.UUID,
    body: LinkIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
    response: Response,
) -> LinkItem:
    """A link a person makes: ``manual`` and ``confirmed`` at once (201). A pair whose link was
    rejected (or unlinked) is linked again: that link becomes ``confirmed`` and ``manual``, its
    reject reason is cleared, and the answer is 200 with it. 409 ``link_exists`` when the pair
    is proposed or confirmed already (``existing_link_id`` names it)."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        await _check_ends(session, project_id, body)
        ends = {c: getattr(body, c) for c in END_COLUMNS}
        created = (
            await session.execute(
                pg_insert(PmoLink)
                .values(
                    tenant_id=user.tenant_id,
                    project_id=project_id,
                    kind=body.kind,
                    status="confirmed",
                    basis="manual",
                    confidence="high",
                    decided_by=user.user_id,
                    decided_at=func.now(),
                    **ends,
                )
                .on_conflict_do_nothing()
                .returning(PmoLink.id)
            )
        ).scalar_one_or_none()
        if created is None:
            existing = (
                await session.execute(
                    select(PmoLink).where(
                        PmoLink.project_id == project_id,
                        PmoLink.kind == body.kind,
                        *(getattr(PmoLink, c) == ends[c] for c, _ in ENDS[body.kind]),
                    )
                )
            ).scalar_one()
            if existing.status == "rejected":
                relinked, _ = await _decide(
                    session,
                    user,
                    project_id,
                    [existing.id],
                    ("rejected",),
                    {**_RELINKED, "basis": "manual", "confidence": "high"},
                )
                if relinked:
                    await _audit_relinked(session, user, project_id, relinked, via="manual")
                    await session.refresh(existing)
                    [item] = await link_items(session, project_id, [existing])
                    response.status_code = 200
                    return item
            raise PmoError(
                409,
                "link_exists",
                existing_link_id=str(existing.id),
                existing_status=existing.status,
            )
        await record_event(
            session,
            user,
            action="pmo.link.created",
            target_type="pmo_link",
            target_id=str(created),
            data={
                "project_id": str(project_id),
                "kind": body.kind,
                **{c: str(v) for c, v in ends.items() if v is not None},
            },
        )
        link = (await session.execute(select(PmoLink).where(PmoLink.id == created))).scalar_one()
        [item] = await link_items(session, project_id, [link])
        return item


async def _decide(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    ids: list[uuid.UUID],
    from_statuses: tuple[LinkStatus, ...],
    values: dict[str, Any],
) -> tuple[list[str], int]:
    """Move the project's links among ``ids`` that are in ``from_statuses``; (changed, ignored)."""
    asked = set(ids)
    changed = await session.execute(
        update(PmoLink)
        .where(
            PmoLink.id.in_(asked),
            PmoLink.project_id == project_id,
            PmoLink.status.in_(from_statuses),
        )
        .values(decided_by=user.user_id, decided_at=func.now(), **values)
        .returning(PmoLink.id)
    )
    done = sorted(str(i) for i in changed.scalars())
    return done, len(asked) - len(done)


# A rejected link made confirmed again: the reject reason goes (a check ties it to rejected).
_RELINKED: Final[dict[str, Any]] = {"status": "confirmed", "reject_reason": None}


async def _audit_relinked(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    ids: list[str],
    *,
    via: Literal["manual", "confirm"],
) -> None:
    await record_event(
        session,
        user,
        action="pmo.link.relinked",
        target_type="project",
        target_id=str(project_id),
        data={"ids": ids, "count": len(ids), "via": via},
    )


@links_router.post("/projects/{project_id}/pmo/links/confirm")
async def confirm_links(
    project_id: uuid.UUID,
    body: IdsIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
) -> Confirmed:
    """Confirm proposed links of the project, and link rejected ones again (their reject
    reason is cleared, ``pmo.link.relinked``). Any other id (confirmed already, another
    project, or none at all) is ignored and counted."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        done, _ = await _decide(
            session, user, project_id, body.ids, ("proposed",), {"status": "confirmed"}
        )
        relinked, _ = await _decide(session, user, project_id, body.ids, ("rejected",), _RELINKED)
        ignored = len(set(body.ids)) - len(done) - len(relinked)
        if relinked:
            await _audit_relinked(session, user, project_id, relinked, via="confirm")
        await record_event(
            session,
            user,
            action="pmo.links.confirmed",
            target_type="project",
            target_id=str(project_id),
            data={"ids": done, "count": len(done)},
        )
    return Confirmed(confirmed=len(done) + len(relinked), ignored=ignored)


@links_router.post("/projects/{project_id}/pmo/links/reject")
async def reject_links(
    project_id: uuid.UUID,
    body: RejectIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
) -> Rejected:
    """Reject proposed or confirmed links of the project (rejecting a confirmed link is the
    unlink). The reason is required, 1 to 500 characters. The pair is never proposed again."""
    reason = (body.reason or "").strip()
    if not 1 <= len(reason) <= MAX_REASON:
        raise PmoError(422, "reject_reason_required")
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        done, ignored = await _decide(
            session,
            user,
            project_id,
            body.ids,
            ("proposed", "confirmed"),
            {"status": "rejected", "reject_reason": reason},
        )
        await record_event(
            session,
            user,
            action="pmo.links.rejected",
            target_type="project",
            target_id=str(project_id),
            data={"ids": done, "count": len(done), "reason": reason},
        )
    return Rejected(rejected=len(done), ignored=ignored)


@links_router.post("/projects/{project_id}/pmo/links/propose", status_code=202)
async def propose_links(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))]
) -> Proposing:
    """Ask for link proposals now (one job; none is added while one is waiting to start)."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        await request_proposals(session, user.tenant_id, project_id)
    return Proposing(proposing=True)
