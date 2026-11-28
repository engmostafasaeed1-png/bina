"""Hand-made rows for the Overview tests and the speed check: SQL as the table owner, so
nothing here goes through the application. Test harness only (also used by
``frontend/e2e/speed_fixtures.py``)."""

import json
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


async def add_project(
    owner: AsyncEngine, tenant: uuid.UUID, name: str, code: str | None = None
) -> uuid.UUID:
    project = uuid.uuid4()
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into projects (id, tenant_id, name, code, created_by) "
                "values (:p, :t, :n, :c, 'u')"
            ),
            {"p": project, "t": tenant, "n": name, "c": code or name[:3]},
        )
    return project


async def add_import(owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, kind: str) -> Any:
    async with owner.begin() as conn:
        return (
            await conn.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, status, "
                    "created_by) values (:t, :p, :k, 'done', 'u') returning id"
                ),
                {"t": tenant, "p": project, "k": kind},
            )
        ).scalar_one()


async def add_mail(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, number: str, reply_by: date
) -> None:
    import_id = await add_import(owner, tenant, project, "aconex")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into mail_items (tenant_id, project_id, mail_number, category, direction, "
                "sent_on, response_required_by, thread_root, first_import_id, last_import_id) "
                "values (:t, :p, :m, 'letter', 'incoming', :d, :r, :m, :i, :i)"
            ),
            {"t": tenant, "p": project, "m": number, "d": date(2026, 1, 5), "r": reply_by,
             "i": import_id},
        )  # fmt: skip


async def add_clock(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, due: date, owed_by: str = "us"
) -> None:
    """A running clock on a new contract of ``project`` (with a register and a confirmed duty)."""
    contract, register, duty, event = (uuid.uuid4() for _ in range(4))
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into contracts (id, tenant_id, project_id, title, form, "
                "governing_language, governing_law, is_main) "
                "values (:c, :t, :p, 'Works', 'fidic_2017_red', 'en', 'SA', false)"
            ),
            {"c": contract, "t": tenant, "p": project},
        )
        await conn.execute(
            text(
                "insert into registers (id, tenant_id, contract_id, version, status) "
                "values (:r, :t, :c, 1, 'ready')"
            ),
            {"r": register, "t": tenant, "c": contract},
        )
        await conn.execute(
            text(
                "insert into notice_duties (id, tenant_id, register_id, contract_id, clause_ref, "
                "title, kind, period_value, period_unit, source_role, citations, status, "
                "decided_by, decided_at, owed_by) values (:d, :t, :r, :c, '20.1', 'Duty', "
                "'notice_to_send', 28, 'calendar_days', 'general_conditions', cast(:cit as jsonb), "
                "'confirmed', 'u', now(), :o)"
            ),
            {
                "d": duty,
                "t": tenant,
                "r": register,
                "c": contract,
                "o": owed_by,
                "cit": json.dumps(
                    [
                        {
                            "document_id": str(uuid.uuid4()),
                            "document_title": "GC",
                            "start_page": 1,
                            "end_page": 1,
                            "cited_text": "Synthetic.",
                        }
                    ]
                ),
            },  # fmt: skip
        )
        await conn.execute(
            text(
                "insert into possible_events (id, tenant_id, contract_id, duty_id, kind, what, "
                "event_date, source) values (:e, :t, :c, :d, 'trigger', 'An event.', :ed, 'manual')"
            ),
            {"e": event, "t": tenant, "c": contract, "d": duty, "ed": due - timedelta(days=28)},
        )
        await conn.execute(
            text(
                "insert into clocks (tenant_id, contract_id, duty_id, event_id, start_date, "
                "start_reason, due_date, explanation_en, explanation_ar, "
                "falls_on_non_working_day, owner_user_id, status, created_by) values "
                "(:t, :c, :d, :e, :s, 'Event.', :due, '28 days.', 'Ar.', false, 'u', 'running', "
                "'u')"
            ),
            {
                "t": tenant,
                "c": contract,
                "d": duty,
                "e": event,
                "s": due - timedelta(days=28),
                "due": due,
            },
        )


async def seed_project(
    owner: AsyncEngine, tenant: uuid.UUID, name: str, today: date, code: str | None = None
) -> uuid.UUID:
    """One project with a baseline and two later updates, linked cost, mail, change records and
    two running clocks (one of ours, one of theirs)."""
    project = await add_project(owner, tenant, name, code)
    async with owner.begin() as conn:

        async def one(sql: str, **params: Any) -> Any:
            result = await conn.execute(text(sql), {"t": tenant, "p": project, **params})
            return result.scalar_one()

        async def imported(kind: str) -> uuid.UUID:
            made: uuid.UUID = await one(
                "insert into pmo_imports (tenant_id, project_id, source_kind, status, created_by, "
                "finished_at) values (:t, :p, :k, 'done', 'u', now()) returning id",
                k=kind,
            )
            return made

        p6 = await imported("p6_xer")
        unifier = await imported("unifier")
        erp = await imported("erp")
        await conn.execute(
            text(
                "insert into pmo_projects (tenant_id, project_id, currency, erp_system, "
                "updated_by) values (:t, :p, 'SAR', 'sap_s4hana', 'u')"
            ),
            {"t": tenant, "p": project},
        )
        start = datetime.combine(today - timedelta(days=90), datetime.min.time())
        for n in range(3):
            update = await one(
                "insert into schedule_updates (id, tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, finish_date, is_baseline, "
                "critical_rule, critical_float_hours) values (gen_random_uuid(), :t, :p, :i, "
                "'TWR', 'Tower', :d, :f, :b, 'total_float', 0) returning id",
                i=p6,
                d=start + timedelta(days=30 * n),
                f=start + timedelta(days=200 + 15 * n),
                b=n == 0,
            )
            for code, pct in (("A1", 100), ("A2", 40 + 10 * n), ("A3", 0)):
                await conn.execute(
                    text(
                        "insert into schedule_activities (tenant_id, update_id, source_id, code, "
                        "name, status, is_critical, original_duration_hours, percent_complete, "
                        "target_start, target_finish) values (:t, :u, :c, :c, :c, :s, false, 80, "
                        ":pc, :ts, :tf)"
                    ),
                    {
                        "t": tenant,
                        "u": update,
                        "c": code,
                        "s": "complete" if pct == 100 else "in_progress",
                        "pc": pct,
                        "ts": start,
                        "tf": start + timedelta(days=150),
                    },
                )
                await conn.execute(
                    text(
                        "insert into schedule_assignments (tenant_id, update_id, "
                        "activity_source_id, target_cost) values (:t, :u, :c, 500)"
                    ),
                    {"t": tenant, "u": update, "c": code},
                )
        snapshot = await one(
            "insert into cost_snapshots (tenant_id, project_id, import_id, erp_system, kind, "
            "as_of) values (:t, :p, :i, 'sap_s4hana', 'budget', :d) returning id",
            i=erp,
            d=today,
        )
        line_set = await one(
            "insert into cost_line_sets (tenant_id, project_id, import_id, erp_system, mode, "
            "kinds) values (:t, :p, :i, 'sap_s4hana', 'key', array['actual_cost']) returning id",
            i=erp,
        )
        for code in ("A1", "A2", "A3"):
            element = await one(
                "insert into cost_elements (tenant_id, project_id, erp_system, code) "
                "values (:t, :p, 'sap_s4hana', :c) returning id",
                c=f"E-{code}",
            )
            await conn.execute(
                text(
                    "insert into cost_snapshot_lines (tenant_id, project_id, snapshot_id, "
                    "cost_element_id, amount_project, project_currency) "
                    "values (:t, :p, :s, :e, 1000, 'SAR')"
                ),
                {"t": tenant, "p": project, "s": snapshot, "e": element},
            )
            await conn.execute(
                text(
                    "insert into cost_lines (tenant_id, project_id, set_id, erp_system, kind, "
                    "row_hash, cost_element_id, posting_date, amount_project, project_currency) "
                    "values (:t, :p, :s, 'sap_s4hana', 'actual_cost', :h, :e, :d, 300, 'SAR')"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "s": line_set,
                    "e": element,
                    "h": f"{project}-{code}",
                    "d": today - timedelta(days=60),
                },
            )
            for status in ("confirmed", "proposed"):
                await conn.execute(
                    text(
                        "insert into pmo_links (tenant_id, project_id, kind, activity_code, "
                        "cost_element_id, status, basis, confidence, decided_by, decided_at) "
                        "values (:t, :p, 'activity_cost_element', :a, :e, :s, 'code_match', "
                        "'high', "
                        "case when :s = 'confirmed' then 'u' end, "
                        "case when :s = 'confirmed' then now() end)"
                    ),
                    {
                        "t": tenant,
                        "p": project,
                        "a": code if status == "confirmed" else f"X-{code}",
                        "e": element,
                        "s": status,
                    },
                )
        for n in range(4):
            await conn.execute(
                text(
                    "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                    "record_number, status_raw, approved_amount, currency, first_import_id, "
                    "last_import_id) values (:t, :p, 'Change Order', 'change_order', :n, :s, "
                    "100, 'SAR', :i, :i)"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "n": f"CO-{n}",
                    "s": "Approved" if n % 2 else "Pending",
                    "i": unifier,
                },
            )
    for n in range(3):
        await add_mail(owner, tenant, project, f"M-{n}", today + timedelta(days=3 + n))
    await add_clock(owner, tenant, project, today + timedelta(days=4 + len(name)))
    await add_clock(owner, tenant, project, today - timedelta(days=2), owed_by="other_side")
    return project
