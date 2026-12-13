"""The PMO agent's simple read tools: lists of the project's updates, activities, cost elements,
change records, mail, notice clocks and links, and the calculator.

Each uses the helper the screens use and computes no rule again. A row is a short id and
figures; the text that came from imports (names, subjects, titles) goes in the result's text
block. Every list takes ``limit`` (at most 50, default 20) and says how many rows matched
(``total``). Project tools refuse a portfolio chat with ``project_only``.
"""

import re
import uuid
from datetime import date, datetime
from typing import Any, Final
from urllib.parse import quote

from sqlalchemy import func, select

from app.agent_core.calc import MAX_EXPRESSION, evaluate, plain
from app.agent_core.results import ToolError
from app.notices import clocks
from app.notices.sides import OwedBy
from app.pmo import cost, schedule
from app.pmo.change_status import is_approved
from app.pmo.links import confirmed_links
from app.pmo.links_api import link_items
from app.pmo.mail_api import AWAITING_REPLY
from app.pmo.models import CostElement, LinkKind, MailItem, PmoLink, UnifierRecord
from app.pmo.unifier_api import record_filters
from app.pmo_agent.tools.base import (
    LIMIT_SCHEMA,
    PmoTool,
    PmoToolContext,
    Ref,
    ToolOutput,
    limit_of,
    next_ref,
    object_schema,
    require_cost,
    require_notices,
    require_project,
    result,
    text_of,
    tool,
)
from app.projects.models import Contract

NOT_BLANK: Final = r"[\s\S]*\S[\s\S]*"
QUERY: Final[dict[str, Any]] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 200,
    "pattern": NOT_BLANK,
    "description": "text to look for",
}
CODE: Final[dict[str, Any]] = {"type": "string", "minLength": 1, "maxLength": 200}
STATUS_CHARS: Final = 40
CURRENCY: Final = re.compile(r"[A-Z]{3}")
ID_CODE: Final = re.compile(r"[A-Za-z0-9]+(?:[-_/.][A-Za-z0-9]+)*")
MAX_CODE_CHARS: Final = 32
NUMBERED_CODE: Final = re.compile(r"X\d+")  # the form of a numbered id: always from next_ref
LINK_KINDS: Final[tuple[LinkKind, ...]] = (
    "activity_cost_element",
    "mail_unifier",
    "unifier_cost_element",
)


def iso_day(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    return (value.date() if isinstance(value, datetime) else value).isoformat()


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def ref_id(ctx: PmoToolContext, prefix: str, code: str) -> str:
    """The id ``<prefix><code>`` of a record, for a code the id grammar can carry (letters and
    digits joined by - _ / or ., at most 32 characters). Any other code (a space, ``#``, Arabic
    text, a long run, or ``X<n>``, the form of a numbered id) gets a numbered ``<prefix>X<n>`` id
    and goes in the text block instead (see ``result``), so an import's free text never
    reaches the head."""
    cleaned = text_of(code)
    if (
        len(cleaned) <= MAX_CODE_CHARS
        and ID_CODE.fullmatch(cleaned)
        and not NUMBERED_CODE.fullmatch(cleaned)
    ):
        return f"{prefix}{cleaned}"
    key = next_ref(ctx, f"{prefix}X", cleaned)
    ctx.codes[key] = cleaned
    return key


def activity_ref(pid: uuid.UUID, code: str, name: str) -> Ref:
    return Ref(
        "activity",
        text_of(f"{code} — {name}"),
        f"/projects/{pid}/schedule?activity={quote(code, safe='')}",
    )


def element_ref(pid: uuid.UUID, code: str, name: str | None) -> Ref:
    return Ref(
        "cost_element",
        text_of(f"{code} — {name}" if name else code),
        f"/projects/{pid}/cost?element={quote(code, safe='')}",
    )


def record_ref(pid: uuid.UUID, number: str, title: str | None) -> Ref:
    return Ref(
        "change_record",
        text_of(f"{number} — {title}" if title else number),
        f"/projects/{pid}/change-records?record={quote(number, safe='')}",
    )


def mail_ref(pid: uuid.UUID, mail_id: uuid.UUID, number: str, subject: str | None) -> Ref:
    return Ref(
        "mail",
        text_of(f"{number} — {subject}" if subject else number),
        f"/projects/{pid}/correspondence/{mail_id}",
    )


def activity_slip(
    a: schedule.ActivityView, dates: dict[str, tuple[datetime | None, datetime | None]]
) -> int | None:
    """Days the activity's finish (actual, else early) lies after its baseline finish matched by
    code; none when either is missing."""
    finish = a.actual_finish or a.early_finish
    planned = dates.get(a.code, (None, None))[1]
    if finish is None or planned is None:
        return None
    return (finish.date() - planned.date()).days


def rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


# --- the schedule ------------------------------------------------------------------------


async def get_schedule_updates(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    async with ctx.session_factory(ctx.tenant_id) as session:
        updates = await schedule.list_updates(session, pid)
        baseline_id = await schedule.current_baseline(session, pid)
    baseline_finish = next((u.finish_date for u in updates if u.id == baseline_id), None)
    rows = []
    refs: dict[str, Ref] = {}
    for u in reversed(updates[-limit_of(args) :]):
        change = None
        if u.finish_date is not None and baseline_finish is not None:
            change = (u.finish_date.date() - baseline_finish.date()).days
        key = f"U{u.number}"
        rows.append(
            {
                "id": key,
                "data_date": iso_day(u.data_date),
                "finish": iso_day(u.finish_date),
                "change_vs_previous_days": u.finish_change_days,
                "change_vs_baseline_days": change,
                "baseline": u.is_baseline,
            }
        )
        refs[key] = Ref("update", f"Update {u.number}", f"/projects/{pid}/schedule")
    return result(ctx, {"updates": rows, "total": len(updates)}, refs=refs)


async def list_activities(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    limit = limit_of(args)
    mode = args.get("filter", "all")
    async with ctx.session_factory(ctx.tenant_id) as session:
        update = await schedule.latest_update(session, pid)
        if update is None:
            return result(ctx, {"activities": [], "total": 0})
        baseline = await schedule.current_baseline(session, pid)
        found, total = await schedule.activities(
            session,
            update,
            critical_only=mode == "critical",
            q=args.get("q"),
            wbs=args.get("wbs"),
            limit=None if mode == "late" else limit,
        )
        dates = (
            await schedule.baseline_dates(session, baseline, [a.code for a in found])
            if baseline is not None
            else {}
        )
    rows: list[tuple[int | None, Any]] = []
    unmatched = 0
    for a in found:
        if dates.get(a.code, (None, None))[1] is None:
            unmatched += 1
        rows.append((activity_slip(a, dates), a))
    if mode == "late":
        rows = sorted(
            (r for r in rows if r[0] is not None and r[0] > 0),
            key=lambda r: (-(r[0] or 0), r[1].code),
        )
        total = len(rows)
        rows = rows[:limit]
    shown = []
    texts = []
    refs: dict[str, Ref] = {}
    for slip, a in rows:
        key = ref_id(ctx, "A:", a.code)
        shown.append(
            {
                "id": key,
                "float_days": rounded(a.total_float_days),
                "pct": rounded(a.percent_complete),
                "finish": iso_day(a.actual_finish or a.early_finish),
                "slip_days": slip,
                "critical": a.is_critical,
            }
        )
        texts.append((key, a.name))
        refs[key] = activity_ref(pid, a.code, a.name)
    data = {
        "activities": shown,
        "total": total,
        "baseline": baseline is not None,
        "unmatched": unmatched,
    }
    return result(ctx, data, texts, refs)


# --- cost --------------------------------------------------------------------------------


async def get_cost_elements(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    require_cost(ctx)
    async with ctx.session_factory(ctx.tenant_id) as session:
        elements = await cost.element_totals(session, pid, q=args.get("q"))
    # overrun: the larger of committed and actual, beyond the budget
    ranked = [(max(e.committed, e.actual) - e.budget, e) for e in elements]
    if args.get("sort", "overrun") == "budget":
        ranked.sort(key=lambda r: (-r[1].budget, r[1].code))
    else:
        ranked.sort(key=lambda r: (-r[0], r[1].code))
    rows = []
    texts = []
    refs: dict[str, Ref] = {}
    for overrun, e in ranked[: limit_of(args)]:
        key = ref_id(ctx, "CE:", e.code)
        rows.append(
            {
                "id": key,
                "budget": e.budget,
                "committed": e.committed,
                "actual": e.actual,
                "overrun": overrun,
            }
        )
        texts.append((key, e.name))
        refs[key] = element_ref(pid, e.code, e.name)
    return result(ctx, {"cost_elements": rows, "total": len(elements)}, texts, refs)


# --- change records and mail -------------------------------------------------------------


async def list_change_records(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    only_open = bool(args.get("open"))
    overdue = bool(args.get("overdue"))
    async with ctx.session_factory(ctx.tenant_id) as session:
        on = await clocks.company_today(session, ctx.tenant_id)
        where = record_filters(pid, q=args.get("q"), open=only_open, overdue=overdue, on=on)
        total = (
            await session.execute(select(func.count()).select_from(UnifierRecord).where(*where))
        ).scalar_one()
        order = (
            (UnifierRecord.due_on.asc().nulls_last(),)
            if only_open or overdue
            else (UnifierRecord.created_on.desc().nulls_last(),)
        )
        found = (
            await session.execute(
                select(UnifierRecord)
                .where(*where)
                .order_by(*order, UnifierRecord.record_number)
                .limit(limit_of(args))
            )
        ).scalars()
        records = list(found)
    rows = []
    texts = []
    refs: dict[str, Ref] = {}
    for r in records:
        key = ref_id(ctx, "CR:", r.record_number)
        approved = is_approved(r.status_raw)
        row: dict[str, Any] = {
            "id": key,
            "approved": approved,
            "open": not approved,
            "due": iso_day(r.due_on),
        }
        if ctx.cost_visible:
            row["amount"] = r.amount
            row["approved_amount"] = r.approved_amount
            if r.currency and CURRENCY.fullmatch(r.currency):
                row["currency"] = r.currency
        rows.append(row)
        status = text_of(r.status_raw)[:STATUS_CHARS]
        texts.append((key, f"[{status}] {text_of(r.title)}" if status else r.title))
        refs[key] = record_ref(pid, r.record_number, r.title)
    return result(ctx, {"change_records": rows, "total": int(total)}, texts, refs)


async def list_mail(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    awaiting = bool(args.get("awaiting_reply"))
    overdue = bool(args.get("overdue"))
    async with ctx.session_factory(ctx.tenant_id) as session:
        on = await clocks.company_today(session, ctx.tenant_id)
        where: list[Any] = [MailItem.project_id == pid]
        if awaiting or overdue:
            where.extend(AWAITING_REPLY)
        if overdue:
            where.append(MailItem.response_required_by < on)
        if q := args.get("q"):
            pattern = _like(q)
            where.append(
                MailItem.mail_number.ilike(pattern, escape="\\")
                | MailItem.subject.ilike(pattern, escape="\\")
            )
        total = (
            await session.execute(select(func.count()).select_from(MailItem).where(*where))
        ).scalar_one()
        order = (
            (MailItem.response_required_by.asc().nulls_last(),)
            if awaiting or overdue
            else (MailItem.sent_on.desc().nulls_last(),)
        )
        mails = list(
            (
                await session.execute(
                    select(MailItem)
                    .where(*where)
                    .order_by(*order, MailItem.mail_number.desc())
                    .limit(limit_of(args))
                )
            ).scalars()
        )
    rows = []
    texts = []
    refs: dict[str, Ref] = {}
    for m in mails:
        key = ref_id(ctx, "M:", m.mail_number)
        due = m.response_required_by
        rows.append(
            {
                "id": key,
                "direction": m.direction,
                "sent_on": iso_day(m.sent_on),
                "due": iso_day(due),
                "overdue": due is not None and due < on,
            }
        )
        texts.append((key, m.subject))
        refs[key] = mail_ref(pid, m.id, m.mail_number, m.subject)
    return result(ctx, {"mail": rows, "total": int(total)}, texts, refs)


# --- notices -----------------------------------------------------------------------------


async def list_notice_clocks(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    require_notices(ctx)
    side: OwedBy | None = None
    if "side" in args:
        side = "us" if args["side"] == "ours" else "other_side"
    within = args.get("within_days")
    async with ctx.session_factory(ctx.tenant_id) as session:
        on = await clocks.company_today(session, ctx.tenant_id)
        contract_ids = list(
            (await session.execute(select(Contract.id).where(Contract.project_id == pid))).scalars()
        )
        found = await clocks.deadline_clocks(session, on, side, contract_ids)
    chosen = []
    for clock, duty in found:
        facts = clocks.facts(clock, on, immediate=duty.immediate)
        if within is not None and (facts.days_left is None or facts.days_left > within):
            continue
        chosen.append((clock, duty, facts))
    rows = []
    texts = []
    refs: dict[str, Ref] = {}
    for clock, duty, facts in chosen[: limit_of(args)]:
        key = next_ref(ctx, "N", str(clock.id))
        rows.append(
            {
                "id": key,
                "side": "ours" if (duty.owed_by or "us") == "us" else "theirs",
                "status": clock.status,
                "due": iso_day(clock.due_date),
                "days_left": facts.days_left,
                "urgency": facts.urgency,
            }
        )
        texts.append((key, duty.title))
        refs[key] = Ref(
            "notice", text_of(duty.title), f"/projects/{pid}/deadlines?clock={clock.id}"
        )
    return result(ctx, {"notice_clocks": rows, "total": len(chosen)}, texts, refs)


# --- links -------------------------------------------------------------------------------


async def get_links(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    wanted = [k for k in ("activity", "cost_element", "change_record") if args.get(k)]
    if len(wanted) != 1:
        raise ToolError(
            "invalid_input", "Give exactly one of activity, cost_element or change_record."
        )
    which = wanted[0]
    value: str = args[which]
    async with ctx.session_factory(ctx.tenant_id) as session:
        ids: set[uuid.UUID] = set()
        if which == "cost_element":
            ids = set(
                (
                    await session.execute(
                        select(CostElement.id).where(
                            CostElement.project_id == pid, CostElement.code == value
                        )
                    )
                ).scalars()
            )
        elif which == "change_record":
            ids = set(
                (
                    await session.execute(
                        select(UnifierRecord.id).where(
                            UnifierRecord.project_id == pid, UnifierRecord.record_number == value
                        )
                    )
                ).scalars()
            )
        if which != "activity" and not ids:
            raise ToolError("not_found", f"No {which.replace('_', ' ')} {text_of(value)[:64]!r}.")
        links = [link for kind in LINK_KINDS for link in await confirmed_links(session, pid, kind)]
        if which == "activity":
            links = [link for link in links if link.activity_code == value]
        elif which == "cost_element":
            links = [link for link in links if link.cost_element_id in ids]
        else:
            links = [link for link in links if link.unifier_record_id in ids]
        picked = links[: limit_of(args)]
        order = {link.id: n for n, link in enumerate(picked)}
        stored: list[PmoLink] = []
        if order:
            found = await session.execute(select(PmoLink).where(PmoLink.id.in_(list(order))))
            stored = list(found.scalars())
        items = await link_items(session, pid, sorted(stored, key=lambda link: order[link.id]))
    rows = []
    texts: dict[str, str] = {}
    refs: dict[str, Ref] = {}

    def end(kind: str, ident: str, label: str) -> str:
        code = label.split(" — ")[0]
        if kind == "activity":
            key, ref = (
                ref_id(ctx, "A:", ident),
                Ref(
                    "activity",
                    text_of(label),
                    f"/projects/{pid}/schedule?activity={quote(ident, safe='')}",
                ),
            )
        elif kind == "cost_element":
            key, ref = (
                ref_id(ctx, "CE:", code),
                Ref(
                    "cost_element",
                    text_of(label),
                    f"/projects/{pid}/cost?element={quote(code, safe='')}",
                ),
            )
        elif kind == "mail":
            key, ref = (
                ref_id(ctx, "M:", code),
                Ref("mail", text_of(label), f"/projects/{pid}/correspondence/{ident}"),
            )
        else:
            key, ref = (
                ref_id(ctx, "CR:", code),
                Ref(
                    "change_record",
                    text_of(label),
                    f"/projects/{pid}/change-records?record={quote(code, safe='')}",
                ),
            )
        texts[key] = label
        refs[key] = ref
        return key

    for item in items:
        rows.append(
            {
                "kind": item.kind,
                "a": end(item.left.type, item.left.id, item.left.label),
                "b": end(item.right.type, item.right.id, item.right.label),
                "basis": item.basis,
                "confidence": item.confidence,
            }
        )
    return result(ctx, {"links": rows, "total": len(links)}, list(texts.items()), refs)


# --- the calculator ----------------------------------------------------------------------


async def calculate(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    expression = args["expression"]
    return result(ctx, {"expression": expression, "result": plain(evaluate(expression))})


LIST_TOOLS: Final[dict[str, PmoTool]] = {
    t.spec.name: t
    for t in (
        tool(
            "get_schedule_updates",
            "The project's schedule updates, newest first: data date, finish, and the finish's "
            "change in days against the previous update and against the baseline.",
            get_schedule_updates,
            object_schema({"limit": LIMIT_SCHEMA}),
        ),
        tool(
            "list_activities",
            "The latest update's activities: all, critical, or late (finish after the baseline "
            "finish, worst slip first), with float, percent complete, finish and slip in days.",
            list_activities,
            object_schema(
                {
                    "filter": {"type": "string", "enum": ["critical", "late", "all"]},
                    "q": QUERY,
                    "wbs": CODE,
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
        tool(
            "get_cost_elements",
            "Cost elements with budget, committed, actual and overrun (the larger of committed "
            "and actual, less budget), sorted by overrun or budget.",
            get_cost_elements,
            object_schema(
                {
                    "sort": {"type": "string", "enum": ["overrun", "budget"]},
                    "q": QUERY,
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
        tool(
            "list_change_records",
            "Change records (Unifier): status, amount, approved amount and due date; filter "
            "to open or overdue ones, or search by number or title.",
            list_change_records,
            object_schema(
                {
                    "open": {"type": "boolean"},
                    "overdue": {"type": "boolean"},
                    "q": QUERY,
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
        tool(
            "list_mail",
            "Mail from the project's register, newest first; awaiting_reply keeps incoming mail "
            "with a reply-by date nothing answers, overdue those past it.",
            list_mail,
            object_schema(
                {
                    "awaiting_reply": {"type": "boolean"},
                    "overdue": {"type": "boolean"},
                    "q": QUERY,
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
        tool(
            "list_notice_clocks",
            "The project's notice deadline clocks, soonest due first, with days left; ours or "
            "theirs, optionally due within a number of days.",
            list_notice_clocks,
            object_schema(
                {
                    "side": {"type": "string", "enum": ["ours", "theirs"]},
                    "within_days": {"type": "integer", "minimum": 0, "maximum": 3650},
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
        tool(
            "get_links",
            "The confirmed links of one activity (code), cost element (code) or change record "
            "(number) to the other records.",
            get_links,
            object_schema(
                {
                    "activity": CODE,
                    "cost_element": CODE,
                    "change_record": CODE,
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
        tool(
            "calculate",
            "Arithmetic with exact decimals: numbers, + - * / %, signs and parentheses. Use it "
            "for every figure you compute (differences, percentages, sums).",
            calculate,
            object_schema(
                {
                    "expression": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_EXPRESSION,
                        "pattern": NOT_BLANK,
                    }
                },
                ["expression"],
            ),
        ),
    )
}
