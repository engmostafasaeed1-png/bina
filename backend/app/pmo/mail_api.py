"""The mail API: the project's register (searchable) and one mail with its PDFs and thread.

No licence guard here: ``app.pmo.api.router`` includes this router and holds the one
``module_guard("pmo")``.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.models import Document
from app.pmo.models import MailAttachment, MailItem
from app.pmo.reasons import PmoError
from app.pmo.settings import ensure_project
from app.roles import CAN_READ, require_roles

LIST_LIMIT = 200
THREAD_LIMIT = 200  # mails shown of one thread

mail_router = APIRouter(tags=["pmo"])

Category = Literal[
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
]
Direction = Literal["incoming", "outgoing", "other"]


class MailView(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    mail_number: str
    mail_type_raw: str | None
    category: str
    direction: str
    subject: str | None
    from_user: str | None
    from_org: str | None
    to_users: list[str]
    to_orgs: list[str]
    cc: list[str]
    sent_on: date
    sent_at: datetime | None
    response_required_by: date | None
    in_reply_to: str | None
    thread_ref: str | None
    thread_root: str
    status_raw: str | None
    attachment_count: int
    # Ruling T14-R1: another mail of its thread names it in ``in_reply_to``, or was sent later
    # in the opposite direction (our reminder or their chaser is no reply; ``other`` never
    # counts). The screens mark a mail overdue only when this is false.
    has_reply: bool


class MailPage(BaseModel):
    items: list[MailView]
    total: int


class AttachmentView(BaseModel):
    document_id: uuid.UUID
    title: str
    filename: str


class ThreadItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    mail_number: str
    subject: str | None
    sent_on: date
    direction: str


class MailDetail(MailView):
    attachments: list[AttachmentView]
    thread: list[ThreadItem]


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_ATTACHMENTS = (
    select(func.count())
    .select_from(MailAttachment)
    .where(MailAttachment.mail_id == MailItem.id)
    .scalar_subquery()
)
_SIDES = ("incoming", "outgoing")
_LATER = aliased(MailItem)
_HAS_REPLY = (
    exists()
    .where(
        _LATER.project_id == MailItem.project_id,
        _LATER.thread_root == MailItem.thread_root,
        _LATER.id != MailItem.id,
        or_(
            _LATER.in_reply_to == MailItem.mail_number,
            and_(
                MailItem.direction.in_(_SIDES),
                _LATER.direction.in_(_SIDES),
                _LATER.direction != MailItem.direction,
                # later by the sent time; on the same day only when both times are known
                or_(
                    _LATER.sent_on > MailItem.sent_on,
                    and_(
                        _LATER.sent_on == MailItem.sent_on,
                        _LATER.sent_at > MailItem.sent_at,
                    ),
                ),
            ),
        ),
    )
    .correlate(MailItem)
)
_ORDER = (
    MailItem.sent_on.desc(),
    MailItem.sent_at.desc().nulls_last(),
    MailItem.mail_number.desc(),
)


def _view(mail: MailItem, attachments: int, has_reply: bool) -> MailView:
    return MailView(
        id=mail.id,
        project_id=mail.project_id,
        mail_number=mail.mail_number,
        mail_type_raw=mail.mail_type_raw,
        category=mail.category,
        direction=mail.direction,
        subject=mail.subject,
        from_user=mail.from_user,
        from_org=mail.from_org,
        to_users=list(mail.to_users),
        to_orgs=list(mail.to_orgs),
        cc=list(mail.cc),
        sent_on=mail.sent_on,
        sent_at=mail.sent_at,
        response_required_by=mail.response_required_by,
        in_reply_to=mail.in_reply_to,
        thread_ref=mail.thread_ref,
        thread_root=mail.thread_root,
        status_raw=mail.status_raw,
        attachment_count=attachments,
        has_reply=has_reply,
    )


@mail_router.get("/projects/{project_id}/pmo/mail")
async def list_mail(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    category: Category | None = None,
    direction: Direction | None = None,
    from_org: Annotated[str | None, Query(max_length=200)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sent_from: date | None = None,
    sent_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=LIST_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MailPage:
    """The project's mail, newest first. ``from_org`` is part of an organisation name and ``q``
    part of a mail number or subject (any case); ``sent_from`` / ``sent_to`` are inclusive."""
    where = [MailItem.project_id == project_id]
    if category:
        where.append(MailItem.category == category)
    if direction:
        where.append(MailItem.direction == direction)
    if from_org:
        where.append(MailItem.from_org.ilike(_like(from_org), escape="\\"))
    if q:
        pattern = _like(q)
        where.append(
            or_(
                MailItem.mail_number.ilike(pattern, escape="\\"),
                MailItem.subject.ilike(pattern, escape="\\"),
            )
        )
    if sent_from:
        where.append(MailItem.sent_on >= sent_from)
    if sent_to:
        where.append(MailItem.sent_on <= sent_to)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        total = (
            await session.execute(select(func.count()).select_from(MailItem).where(*where))
        ).scalar_one()
        found = await session.execute(
            select(MailItem, _ATTACHMENTS, _HAS_REPLY)
            .where(*where)
            .order_by(*_ORDER)
            .limit(limit)
            .offset(offset)
        )
        return MailPage(items=[_view(m, n, r) for m, n, r in found], total=int(total))


@mail_router.get("/pmo/mail/{mail_id}")
async def get_mail(
    mail_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> MailDetail:
    """One mail with its PDFs and the mails of its thread, in the order they were sent."""
    async with tenant_session(user.tenant_id) as session:
        found = (
            await session.execute(
                select(MailItem, _ATTACHMENTS, _HAS_REPLY).where(MailItem.id == mail_id)
            )
        ).one_or_none()
        if found is None:
            raise PmoError(404, "mail_not_found")
        mail, count, has_reply = found
        attachments = await session.execute(
            select(MailAttachment.document_id, Document.title, MailAttachment.filename)
            .join(Document, Document.id == MailAttachment.document_id)
            .where(MailAttachment.mail_id == mail_id)
            .order_by(MailAttachment.filename)
        )
        thread = await session.execute(
            select(MailItem)
            .where(MailItem.project_id == mail.project_id, MailItem.thread_root == mail.thread_root)
            .order_by(MailItem.sent_on, MailItem.sent_at.nulls_last(), MailItem.mail_number)
            .limit(THREAD_LIMIT)
        )
        return MailDetail(
            **_view(mail, count, has_reply).model_dump(),
            attachments=[
                AttachmentView(document_id=d, title=t, filename=f) for d, t, f in attachments
            ],
            thread=[ThreadItem.model_validate(m) for m in thread.scalars()],
        )
