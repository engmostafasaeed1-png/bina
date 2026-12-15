"""The PMO agent's decision inbox: ``get_decision_inbox``, everything waiting on us, ranked.

Five kinds of item: notice duties to confirm, our running notice clocks, open change records due
within 14 days or overdue, the proposed links to review (one item per project) and incoming mail
awaiting our reply. In a project chat it covers that project, in a portfolio chat all of them
(each item then carries its project as a ``P<n>`` id). Ranking: the soonest due first, overdue
at the top and items with no date after the dated ones, then the larger amount first (only when
the user may see money). Labels and titles go only in the result's text block.
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import func, select

from app.notices import clocks
from app.notices.models import NoticeDuty
from app.pmo.change_status import approved_sql
from app.pmo.mail_api import AWAITING_REPLY
from app.pmo.models import MailItem, PmoLink, UnifierRecord
from app.pmo_agent.tools.base import (
    LIMIT_SCHEMA,
    PmoTool,
    PmoToolContext,
    Ref,
    ToolOutput,
    Visual,
    limit_of,
    next_ref,
    object_schema,
    result,
    text_of,
    tool,
)
from app.pmo_agent.tools.lists import (
    CURRENCY,
    STATUS_CHARS,
    mail_ref,
    record_ref,
    ref_id,
)
from app.projects.models import Contract, Project
from app.tenders.levelling import json_safe

RECORD_WINDOW_DAYS: Final = 14
SCAN: Final = 200  # rows read per kind before ranking


@dataclass
class _Item:
    kind: str
    project_id: uuid.UUID
    days_left: int | None
    label: str | None
    make_ref: Any  # () -> (id, Ref | None), called once the item is shown
    amount: Decimal | None = None
    currency: str | None = None
    count: int | None = None


def _rank(item: _Item) -> tuple[bool, int, Decimal]:
    return (item.days_left is None, item.days_left or 0, -(item.amount or Decimal(0)))


async def _duties(
    session: Any, ctx: PmoToolContext, pid: uuid.UUID | None, items: list[_Item]
) -> None:
    where = [] if pid is None else [Contract.project_id == pid]
    rows = await session.execute(
        select(NoticeDuty, Contract.project_id)
        .join(Contract, Contract.id == NoticeDuty.contract_id)
        .where(NoticeDuty.status == "proposed", *where)
        .order_by(NoticeDuty.title, NoticeDuty.id)
        .limit(SCAN)
    )
    for duty, project_id in rows:

        def make(duty: Any = duty, project_id: uuid.UUID = project_id) -> tuple[str, Ref]:
            return (
                next_ref(ctx, "N", f"duty:{duty.id}"),
                Ref("notice", text_of(duty.title), f"/projects/{project_id}/contract"),
            )

        items.append(_Item("confirm_duty", project_id, None, duty.title, make))


async def _clocks(
    session: Any, ctx: PmoToolContext, pid: uuid.UUID | None, on: date, items: list[_Item]
) -> None:
    contracts = await session.execute(
        select(Contract.id, Contract.project_id).where(
            *([] if pid is None else [Contract.project_id == pid])
        )
    )
    project_of = {cid: p for cid, p in contracts}
    ours = await clocks.deadline_clocks(
        session, on, "us", None if pid is None else list(project_of)
    )
    for clock, duty in ours:
        if clock.status != "running" or (duty.owed_by or "us") != "us":
            continue
        project_id = project_of.get(clock.contract_id)
        if project_id is None:
            continue
        facts = clocks.facts(clock, on, immediate=duty.immediate)

        def make(
            clock: Any = clock, duty: Any = duty, project_id: uuid.UUID = project_id
        ) -> tuple[str, Ref]:
            return (
                next_ref(ctx, "N", str(clock.id)),
                Ref(
                    "notice",
                    text_of(duty.title),
                    f"/projects/{project_id}/deadlines?clock={clock.id}",
                ),
            )

        items.append(_Item("our_clock", project_id, facts.days_left, duty.title, make))


async def _records(
    session: Any, ctx: PmoToolContext, pid: uuid.UUID | None, on: date, items: list[_Item]
) -> None:
    where = [
        UnifierRecord.due_on.is_not(None),
        UnifierRecord.due_on <= on + timedelta(days=RECORD_WINDOW_DAYS),
        ~approved_sql(UnifierRecord.status_raw),
    ]
    if pid is not None:
        where.append(UnifierRecord.project_id == pid)
    found = await session.execute(
        select(UnifierRecord)
        .where(*where)
        .order_by(UnifierRecord.due_on, UnifierRecord.record_number)
        .limit(SCAN)
    )
    for r in found.scalars():
        status = text_of(r.status_raw)[:STATUS_CHARS]
        label = f"[{status}] {text_of(r.title)}" if status else r.title
        amount = r.amount if ctx.cost_visible else None
        currency = (
            r.currency
            if ctx.cost_visible and r.currency and CURRENCY.fullmatch(r.currency)
            else None
        )

        def make(r: Any = r) -> tuple[str, Ref]:
            ref = record_ref(r.project_id, r.record_number, r.title)
            return ref_id(ctx, "CR:", r.record_number), ref

        items.append(
            _Item(
                "change_record",
                r.project_id,
                (r.due_on - on).days,
                label,
                make,
                amount,
                currency,
            )
        )


async def _mail(
    session: Any, ctx: PmoToolContext, pid: uuid.UUID | None, on: date, items: list[_Item]
) -> None:
    where: list[Any] = [*AWAITING_REPLY]
    if pid is not None:
        where.append(MailItem.project_id == pid)
    found = await session.execute(
        select(MailItem)
        .where(*where)
        .order_by(MailItem.response_required_by, MailItem.mail_number)
        .limit(SCAN)
    )
    for m in found.scalars():

        def make(m: Any = m) -> tuple[str, Ref]:
            ref = mail_ref(m.project_id, m.id, m.mail_number, m.subject)
            return ref_id(ctx, "M:", m.mail_number), ref

        items.append(
            _Item("reply_mail", m.project_id, (m.response_required_by - on).days, m.subject, make)
        )


async def _links(
    session: Any, ctx: PmoToolContext, pid: uuid.UUID | None, items: list[_Item]
) -> None:
    where = [PmoLink.status == "proposed"]
    if pid is not None:
        where.append(PmoLink.project_id == pid)
    found = await session.execute(
        select(PmoLink.project_id, func.count()).where(*where).group_by(PmoLink.project_id)
    )
    for project_id, count in found:
        items.append(
            _Item(
                "review_links",
                project_id,
                None,
                "Links to review",
                lambda: ("", None),
                count=int(count),
            )
        )


async def get_decision_inbox(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = ctx.project_id
    gaps: list[str] = []
    notices = "notices_claims" in ctx.readable
    pmo = "pmo" in ctx.readable
    items: list[_Item] = []
    names: dict[uuid.UUID, str] = {}
    async with ctx.session_factory(ctx.tenant_id) as session:
        on = await clocks.company_today(session, ctx.tenant_id)
        if notices:
            await _duties(session, ctx, pid, items)
            await _clocks(session, ctx, pid, on, items)
        else:
            gaps.append("notices_not_licensed")
        if pmo:
            await _records(session, ctx, pid, on, items)
            await _mail(session, ctx, pid, on, items)
            await _links(session, ctx, pid, items)
        else:
            gaps.append("pmo_not_licensed")
        if not ctx.cost_visible:
            gaps.append("cost_not_permitted")
        items.sort(key=_rank)
        shown = items[: limit_of(args)]
        if pid is None and shown:
            found = await session.execute(
                select(Project.id, Project.name).where(
                    Project.id.in_({i.project_id for i in shown})
                )
            )
            names = {i: n for i, n in found}

    rows: list[dict[str, Any]] = []
    texts: list[tuple[str, str | None]] = []
    refs: dict[str, Ref] = {}
    table: list[list[Any]] = []
    named: set[uuid.UUID] = set()
    for item in shown:
        project_key: str | None = None
        if pid is None:
            project_key = next_ref(ctx, "P", str(item.project_id))
            if item.project_id not in named:
                named.add(item.project_id)
                texts.append((project_key, names.get(item.project_id)))
                refs[project_key] = Ref(
                    "project",
                    text_of(names.get(item.project_id)),
                    f"/projects/{item.project_id}/overview",
                )
        if item.kind == "review_links":
            key = f"L{project_key or ''}"
            ref: Ref | None = Ref(
                "project",
                "Links to review",
                f"/projects/{item.project_id}/imports?tab=links",
            )
        else:
            key, ref = item.make_ref()
            key = _shown_id(ctx, refs, key, ref, project_key)
        row: dict[str, Any] = {"kind": item.kind, "id": key}
        if item.kind == "review_links":
            row["count"] = item.count
        else:
            row["days_left"] = item.days_left
        if item.amount is not None:
            row["amount"] = item.amount
            if item.currency:
                row["currency"] = item.currency
        if project_key is not None:
            row["project"] = project_key
        rows.append(row)
        texts.append((key, item.label))
        if ref is not None:
            refs[key] = ref
        table.append(
            [
                item.kind,
                key,
                item.days_left,
                item.count,
                item.amount,
                item.currency if item.amount is not None else None,
                project_key,
            ]
        )
    data = {"items": rows, "total": len(items), "gaps": gaps}
    out = result(ctx, data, texts, refs)
    ctx.visuals.append(
        Visual(
            "table",
            json_safe(
                {
                    "title": "decision_inbox",
                    "columns": [
                        "kind",
                        "id",
                        "days_left",
                        "count",
                        "amount",
                        "currency",
                        "project",
                    ],
                    "rows": table,
                }
            ),
        )
    )
    return out


def _shown_id(
    ctx: PmoToolContext,
    refs: dict[str, Ref],
    key: str,
    ref: Ref,
    project_key: str | None,
) -> str:
    """``key``, made ``key@P<n>`` when it is already taken by a record of another project (in
    this result or earlier in the turn)."""
    taken = refs.get(key) or ctx.refs.get(key)
    if taken is None or taken.href == ref.href or project_key is None:
        return key
    return f"{key}@{project_key}"


INBOX_TOOLS: Final[dict[str, PmoTool]] = {
    t.spec.name: t
    for t in (
        tool(
            "get_decision_inbox",
            "Everything waiting on us, ranked: notice duties to confirm, our running notice "
            "clocks, open change records due within 14 days or overdue, proposed links to "
            "review (one item per project) and incoming mail awaiting our reply. Overdue first, "
            "then soonest due, undated last, then larger amounts. In a portfolio chat it covers "
            "all projects.",
            get_decision_inbox,
            object_schema({"limit": LIMIT_SCHEMA}),
        ),
    )
}
