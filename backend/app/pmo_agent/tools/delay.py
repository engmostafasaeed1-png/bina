"""The PMO agent's delay root-cause chain: ``explain_delay``.

It walks the project's confirmed links, server-side and in one call: the finish slip, the
critical or driving activities with their slip against the baseline, their confirmed cost
elements, the change records linked to those elements, and the mail linked to those records.
Our open notice clocks on the project come last, marked as not linked: nothing ties a clock to
a driver. What the walk could not follow is named in ``gaps``. Free text (record titles and
statuses, mail subjects, duty titles) goes only in the result's text block.
"""

import uuid
from collections import defaultdict
from typing import Any, Final

from sqlalchemy import select

from app.notices import clocks
from app.overview.api import updates_days_late
from app.pmo import schedule
from app.pmo.change_status import is_approved
from app.pmo.links import confirmed_links
from app.pmo.mail_api import AWAITING_REPLY
from app.pmo.models import CostElement, MailItem, UnifierRecord
from app.pmo_agent.tools.base import (
    LIMIT_SCHEMA,
    PmoTool,
    PmoToolContext,
    Ref,
    ToolOutput,
    Visual,
    next_ref,
    object_schema,
    require_project,
    result,
    text_of,
    tool,
)
from app.pmo_agent.tools.lists import (
    CURRENCY,
    STATUS_CHARS,
    activity_ref,
    activity_slip,
    element_ref,
    iso_day,
    mail_ref,
    record_ref,
    ref_id,
    rounded,
)
from app.projects.models import Contract

DEFAULT_DRIVERS: Final = 10
MAX_LINKED: Final = 8  # change records, mail and clocks listed
MAX_DRIVERS: Final = 20
DRIVERS_SCHEMA: Final = {
    **LIMIT_SCHEMA,
    "maximum": MAX_DRIVERS,
    "description": "driving activities to follow, at most 20 (default 10)",
}


async def explain_delay(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    limit = int(args.get("limit", DEFAULT_DRIVERS))  # the schema caps it at MAX_DRIVERS
    gaps: list[str] = []
    data: dict[str, Any] = {}
    texts: list[tuple[str, str | None]] = []
    refs: dict[str, Ref] = {}
    async with ctx.session_factory(ctx.tenant_id) as session:
        updates = await schedule.list_updates(session, pid)
        baseline_id = await schedule.current_baseline(session, pid)
        latest = updates[-1] if updates else None
        baseline = next((u for u in updates if u.id == baseline_id), None)
        data["finish"] = {
            "latest": iso_day(latest.finish_date) if latest else None,
            "baseline": iso_day(baseline.finish_date) if baseline else None,
            "days_late": updates_days_late(updates),
        }
        if latest is None:
            gaps.append("no_schedule")
        elif baseline is None:
            gaps.append("no_baseline")
        found: list[schedule.ActivityView] = []
        dates: dict[str, Any] = {}
        if latest is not None:
            found, _ = await schedule.activities(session, latest.id, critical_only=True, limit=None)
            if baseline is not None:
                dates = await schedule.baseline_dates(session, baseline.id, [a.code for a in found])
        slips = {a.code: activity_slip(a, dates) for a in found}
        if baseline is not None:
            unmatched = sum(1 for a in found if dates.get(a.code, (None, None))[1] is None)
            if unmatched:
                gaps.append(f"codes_unmatched:{unmatched}")
        ranked = sorted(
            found, key=lambda a: (slips[a.code] is None, -(slips[a.code] or 0), a.code)
        )[:limit]
        codes = {a.code for a in ranked}

        # drivers -> cost elements
        element_ids_of: dict[str, list[uuid.UUID]] = defaultdict(list)
        for link in await confirmed_links(session, pid, "activity_cost_element"):
            if link.activity_code in codes and link.cost_element_id is not None:
                element_ids_of[link.activity_code].append(link.cost_element_id)
        wanted = {e for ids in element_ids_of.values() for e in ids}
        elements: dict[uuid.UUID, CostElement] = {}
        if wanted:
            found_elements = await session.execute(
                select(CostElement).where(CostElement.id.in_(wanted))
            )
            elements = {e.id: e for e in found_elements.scalars()}

        # cost elements -> change records
        record_ids_of: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)  # element -> records
        for link in await confirmed_links(session, pid, "unifier_cost_element"):
            if link.cost_element_id in elements and link.unifier_record_id is not None:
                record_ids_of[link.cost_element_id].append(link.unifier_record_id)
        record_wanted = {r for ids in record_ids_of.values() for r in ids}
        records: dict[uuid.UUID, UnifierRecord] = {}
        if record_wanted:
            found_records = await session.execute(
                select(UnifierRecord).where(
                    UnifierRecord.project_id == pid, UnifierRecord.id.in_(record_wanted)
                )
            )
            records = {r.id: r for r in found_records.scalars()}
        shown_records = sorted(
            records.values(), key=lambda r: (r.due_on is None, r.due_on, r.record_number)
        )[:MAX_LINKED]
        shown_ids = {r.id for r in shown_records}

        # change records -> mail
        mail_ids_of: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)  # record -> mail
        for link in await confirmed_links(session, pid, "mail_unifier"):
            if link.unifier_record_id in shown_ids and link.mail_id is not None:
                mail_ids_of[link.unifier_record_id].append(link.mail_id)
        mail_wanted = {m for ids in mail_ids_of.values() for m in ids}
        mails: dict[uuid.UUID, MailItem] = {}
        awaiting: set[uuid.UUID] = set()
        if mail_wanted:
            found_mail = await session.execute(
                select(MailItem).where(MailItem.project_id == pid, MailItem.id.in_(mail_wanted))
            )
            mails = {m.id: m for m in found_mail.scalars()}
            waiting = await session.execute(
                select(MailItem.id).where(MailItem.id.in_(mail_wanted), *AWAITING_REPLY)
            )
            awaiting = set(waiting.scalars())
        shown_mail = sorted(
            mails.values(), key=lambda m: (m.sent_on is None, m.sent_on, m.mail_number)
        )[:MAX_LINKED]

        # notice clocks of ours on the project (not linked to any driver)
        notice_rows: list[dict[str, Any]] = []
        if "notices_claims" in ctx.readable:
            on = await clocks.company_today(session, ctx.tenant_id)
            contract_ids = list(
                (
                    await session.execute(select(Contract.id).where(Contract.project_id == pid))
                ).scalars()
            )
            for clock, duty in await clocks.deadline_clocks(session, on, "us", contract_ids):
                if clock.status == "received":
                    continue
                facts = clocks.facts(clock, on, immediate=duty.immediate)
                key = next_ref(ctx, "N", str(clock.id))
                notice_rows.append(
                    {
                        "id": key,
                        "relation": "on_project_not_linked",
                        "due": iso_day(clock.due_date),
                        "days_left": facts.days_left,
                        "urgency": facts.urgency,
                    }
                )
                texts.append((key, duty.title))
                refs[key] = Ref(
                    "notice", text_of(duty.title), f"/projects/{pid}/deadlines?clock={clock.id}"
                )
                if len(notice_rows) >= MAX_LINKED:
                    break

    shown_mail_ids = {m.id for m in shown_mail}
    driver_rows: list[dict[str, Any]] = []
    chain_drivers: list[dict[str, Any]] = []
    for a in ranked:
        key = ref_id(ctx, "A:", a.code)
        element_keys = []
        for eid in dict.fromkeys(element_ids_of.get(a.code, [])):
            e = elements.get(eid)
            if e is not None:
                element_keys.append(ref_id(ctx, "CE:", e.code))
        driver_rows.append(
            {
                "id": key,
                "slip_days": slips[a.code],
                "float_days": rounded(a.total_float_days),
                "percent": rounded(a.percent_complete),
                "cost_elements": element_keys,
            }
        )
        texts.append((key, a.name))
        refs[key] = activity_ref(pid, a.code, a.name)
        driver_records = list(
            dict.fromkeys(
                ref_id(ctx, "CR:", records[rid].record_number)
                for eid in element_ids_of.get(a.code, [])
                for rid in record_ids_of.get(eid, [])
                if rid in shown_ids
            )
        )
        driver_mail = list(
            dict.fromkeys(
                ref_id(ctx, "M:", mails[mid].mail_number)
                for eid in element_ids_of.get(a.code, [])
                for rid in record_ids_of.get(eid, [])
                for mid in mail_ids_of.get(rid, [])
                if mid in shown_mail_ids
            )
        )
        chain_drivers.append(
            {
                "id": key,
                "slip_days": slips[a.code],
                "elements": element_keys,
                "records": driver_records,
                "mail": driver_mail,
            }
        )
    for e in elements.values():
        key = ref_id(ctx, "CE:", e.code)
        refs[key] = element_ref(pid, e.code, e.name)
        texts.append((key, e.name))

    element_code = {eid: e.code for eid, e in elements.items()}
    record_rows: list[dict[str, Any]] = []
    for r in shown_records:
        key = ref_id(ctx, "CR:", r.record_number)
        approved = is_approved(r.status_raw)
        row: dict[str, Any] = {
            "id": key,
            "approved": approved,
            "open": not approved,
            "due": iso_day(r.due_on),
            "elements": [
                ref_id(ctx, "CE:", element_code[eid])
                for eid, rids in record_ids_of.items()
                if r.id in rids
            ],
        }
        if ctx.cost_visible:
            row["amount"] = r.amount
            row["approved_amount"] = r.approved_amount
            if r.currency and CURRENCY.fullmatch(r.currency):
                row["currency"] = r.currency
        record_rows.append(row)
        status = text_of(r.status_raw)[:STATUS_CHARS]
        texts.append((key, f"[{status}] {text_of(r.title)}" if status else r.title))
        refs[key] = record_ref(pid, r.record_number, r.title)
    mail_rows: list[dict[str, Any]] = []
    number_of = {r.id: r.record_number for r in shown_records}
    for m in shown_mail:
        key = ref_id(ctx, "M:", m.mail_number)
        mail_rows.append(
            {
                "id": key,
                "direction": m.direction,
                "sent_on": iso_day(m.sent_on),
                "due": iso_day(m.response_required_by),
                "awaiting_reply": m.id in awaiting,
                "records": [
                    ref_id(ctx, "CR:", number_of[rid])
                    for rid, mids in mail_ids_of.items()
                    if m.id in mids and rid in number_of
                ],
            }
        )
        texts.append((key, m.subject))
        refs[key] = mail_ref(pid, m.id, m.mail_number, m.subject)

    if ranked and not element_ids_of:
        gaps.append("no_links")
    if not ctx.cost_visible:
        gaps.append("cost_not_permitted")
    # gaps and finish first: they are the part a long result must not lose
    head: dict[str, Any] = {"gaps": gaps, "finish": data["finish"]}
    head["drivers"] = driver_rows
    head["records"] = record_rows
    head["mail"] = mail_rows
    if "notices_claims" in ctx.readable:
        head["notices_on_project"] = notice_rows
    data = head
    visual = Visual(
        "chain",
        {"finish": data["finish"], "drivers": chain_drivers},
    )
    return result(ctx, data, texts, refs, visual)


DELAY_TOOLS: Final[dict[str, PmoTool]] = {
    t.spec.name: t
    for t in (
        tool(
            "explain_delay",
            "Why the project finish slipped: walks the confirmed links from the critical or "
            "driving activities (slip against the baseline) to their cost elements, the change "
            "records linked to those, and the mail linked to those records. Lists our open "
            "notice clocks on the project, marked as not linked. Says in gaps what could not "
            "be followed.",
            explain_delay,
            object_schema({"limit": DRIVERS_SCHEMA}),
        ),
    )
}
