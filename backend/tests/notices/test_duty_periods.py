"""Duties read from a real contract: repeated records, periods in hours, duties due at once."""

import uuid
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.types import Citation, ExtractedRecord, ExtractResult
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import clocks
from app.notices.calendar import Period, WorkCalendar, compute_due, immediate_due
from app.notices.email_templates import ReminderContext, render_reminder
from app.notices.prompts import REGISTER_INSTRUCTIONS, REGISTER_KEYS
from app.notices.register import RegisterInput, RegisterSource, map_result
from tests.notices.conftest import (
    add_event,
    add_register,
    make_user,
    owners,
    record,
    seed_contract,
)
from tests.notices.test_register_api import auth, extract_via_api

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)
EVENT_DAY = date(2027, 3, 3)  # a Wednesday
WORK = WorkCalendar()

# --- Periods in hours ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hours", "due"),
    [(1, date(2027, 3, 4)), (24, date(2027, 3, 4)), (25, date(2027, 3, 5)), (72, date(2027, 3, 6))],
)
def test_hours_end_on_the_day_their_last_hour_falls_in(hours: int, due: date) -> None:
    # Counted on the clock from the event, weekends included (6 Mar 2027 is a Saturday).
    assert compute_due(EVENT_DAY, Period(hours, "hours"), WORK).due == due


def test_hours_are_explained_in_both_languages() -> None:
    due = compute_due(EVENT_DAY, Period(24, "hours"), WORK)
    assert "+ 24 hours =" in due.explanation_en
    assert "+ 24 ساعة =" in due.explanation_ar
    assert "+ 2 ساعتان =" in compute_due(EVENT_DAY, Period(2, "hours"), WORK).explanation_ar
    with pytest.raises(ValueError):
        Period(24, "hours", "hijri")


def test_immediate_due_is_the_event_day() -> None:
    due = immediate_due(EVENT_DAY, WORK)
    assert due.due == EVENT_DAY
    assert "due immediately" in due.explanation_en
    assert "فوراً" in due.explanation_ar


# --- Mapping the model's records ----------------------------------------------------------

DOC = uuid.uuid4()
LOADED = RegisterInput(
    contract_id=uuid.uuid4(),
    form="saudi_public_works",
    governing_law="SA",
    sources=[RegisterSource(DOC, "Contract", "general_conditions")],
    gc_missing=False,
)


def _record(page: int = 5, **fields: str) -> ExtractedRecord:
    values = {
        "clause_ref": "20 (ثانياً)",
        "title": "Force majeure notice",
        "kind": "notice_to_send",
        "trigger": "A force majeure event occurs.",
        "period_value": "",
        "period_unit": "",
        "month_calendar": "",
        "immediate": "no",
        "owing_party": "either",
        "source_role": "general_conditions",
        "checklist_key": "sp_force_majeure",
        "standard_only": "no",
    }
    values.update(fields)
    citation = Citation(
        document_id=DOC,
        document_title="Contract",
        start_page=page,
        end_page=page,
        cited_text="Synthetic clause wording.",
    )
    return ExtractedRecord(fields=values, citations=[citation])


def _map(*records: ExtractedRecord) -> Any:
    result = ExtractResult(
        status="done",
        records=list(records),
        uncited_count=0,
        model="fake-model",
        input_tokens=1,
        output_tokens=1,
    )
    return map_result(uuid.uuid4(), uuid.uuid4(), LOADED, result)


def test_a_repeated_record_is_stored_once_with_both_citations() -> None:
    mapped = _map(
        _record(page=5),
        _record(page=6, clause_ref=" 20  (ثانياً) ", title="Force  majeure NOTICE"),
        _record(page=5),
        _record(page=7, clause_ref="59 (ثانياً)", kind="claim", checklist_key=""),
    )
    assert [d.clause_ref for d in mapped.duties] == ["20 (ثانياً)", "59 (ثانياً)"]
    assert [c["start_page"] for c in mapped.duties[0].citations] == [5, 6]
    assert mapped.invalid == 0


def test_records_that_differ_are_kept() -> None:
    mapped = _map(
        _record(),
        _record(kind="claim"),  # another kind
        _record(owing_party="contractor"),  # another party
        _record(period_value="10", period_unit="working_days"),  # another period
        _record(trigger="The force majeure delays the work."),  # another trigger
    )
    assert len(mapped.duties) == 5


def test_hours_and_immediate_are_read() -> None:
    hours, immediate, blank, both = _map(
        _record(clause_ref="57 (ثالثاً)", period_value="24", period_unit="hours"),
        _record(clause_ref="20 (رابعاً)", immediate="yes"),
        _record(clause_ref="32 (هـ)", immediate="maybe"),  # unclear: no, and still valid
        # A number wins over "immediately": the duty keeps its period.
        _record(clause_ref="29", period_value="10", period_unit="working_days", immediate="yes"),
    ).duties
    assert (hours.period_value, hours.period_unit, hours.immediate) == (24, "hours", False)
    assert (immediate.period_value, immediate.immediate) == (None, True)
    assert (blank.period_value, blank.immediate) == (None, False)
    assert (both.period_value, both.immediate) == (10, False)


def test_prompt_asks_for_hours_and_immediate() -> None:
    assert "immediate" in REGISTER_KEYS
    assert "calendar_days | working_days | months | hours" in REGISTER_INSTRUCTIONS
    assert "immediate: yes when" in REGISTER_INSTRUCTIONS
    assert "[أدخل المدة]" in REGISTER_INSTRUCTIONS


def test_reminder_of_an_immediate_duty_counts_no_days() -> None:
    ctx = ReminderContext(
        clock_id=uuid.uuid4(),
        step="new_deadline",
        title="Notice of accident",
        clause_ref="89",
        due_date=EVENT_DAY,
        days_left=-3,
        owner_name="Owner",
        public_app_url="http://localhost:3000",
        immediate=True,
    )
    subject_en, text_en, _ = render_reminder(ctx, "en")
    subject_ar, _, _ = render_reminder(ctx, "ar")
    assert "due immediately" in subject_en and "overdue" not in text_en
    assert "مستحق فوراً" in subject_ar


# --- Confirming (API) -----------------------------------------------------------------------


@pytest.mark.usefixtures("oidc_patched")
async def test_confirm_immediate_and_hours_but_not_a_blank_period(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded, clause_ref="1.1", period_value="", period_unit="", immediate="yes"),
        record(seeded, clause_ref="1.2", period_value="24", period_unit="hours"),
        # "[enter period]": the contract leaves the number blank; a person must decide.
        record(seeded, clause_ref="1.3", period_value="", period_unit="", immediate="no"),
        record(seeded, clause_ref="1.4", period_value="", period_unit="", immediate="yes"),
    )
    by_ref = {d["clause_ref"]: d for d in body["duties"]}
    assert by_ref["1.1"]["immediate"] is True and by_ref["1.1"]["period_value"] is None
    assert by_ref["1.2"]["period_unit"] == "hours"
    assert by_ref["1.3"]["immediate"] is False
    headers = auth(seeded.tenant_id, "contracts_manager")

    def confirm(ref: str, **body: Any) -> Any:
        return client.post(f"/duties/{by_ref[ref]['id']}/confirm", headers=headers, json=body)

    r = await confirm("1.1")
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["immediate"]) == ("confirmed", True)

    r = await confirm("1.2")
    assert r.status_code == 200, r.text
    assert (r.json()["period_value"], r.json()["period_unit"]) == (24, "hours")

    r = await confirm("1.3")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_period")
    # "Immediately" with a number is refused; a person may mark it immediate instead.
    r = await confirm("1.3", immediate=True, period_value=5, period_unit="calendar_days")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_period")
    r = await confirm("1.3", immediate=True)
    assert r.status_code == 200, r.text
    assert r.json()["immediate"] is True

    # A period entered on an immediate duty replaces "immediately".
    r = await confirm("1.4", period_value=3, period_unit="working_days")
    assert r.status_code == 200, r.text
    assert (r.json()["period_value"], r.json()["immediate"]) == (3, False)


async def test_database_refuses_a_period_with_immediate(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    (duty,) = await add_register(owner_engine, seeded, [("9", "notice_to_send", "proposed")])
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update notice_duties set immediate = true where id = :d"), {"d": duty}
            )
    with pytest.raises(IntegrityError):  # confirmed with neither a period nor immediate
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "update notice_duties set period_value = null, period_unit = null, "
                    "status = 'confirmed', decided_by = 'cm', decided_at = now() where id = :d"
                ),
                {"d": duty},
            )


# --- Clocks ---------------------------------------------------------------------------------


@pytest.fixture
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


async def _clock_for(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID, change: str
) -> Any:
    """Start a clock from EVENT_DAY on a confirmed duty whose period columns ``change`` sets."""
    seeded = await seed_contract(owner_engine, store, tenant)
    (duty,) = await add_register(owner_engine, seeded, [("89", "notice_to_send", "confirmed")])
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"update notice_duties set {change} where id = :d"), {"d": duty})
    event_id = await add_event(owner_engine, seeded, duty, EVENT_DAY)
    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id="kc-owner-1",
            directory=owners(tenant),
        )
    async with owner_engine.connect() as conn:
        steps = list(
            await conn.execute(
                text("select step, status from reminder_steps where clock_id = :c"),
                {"c": clock.id},
            )
        )
    return clock, [(s.step, s.status) for s in steps]


@pytest.mark.usefixtures("register_tenants", "fixed_now")
async def test_immediate_clock_is_due_at_once_and_never_overdue(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    clock, steps = await _clock_for(
        owner_engine,
        store,
        register_tenants[0],
        "period_value = null, period_unit = null, immediate = true",
    )
    assert clock.due_date == EVENT_DAY
    assert "due immediately" in (clock.explanation_en or "")
    assert steps == [("new_deadline", "pending")]  # the owner is told at once, nothing more
    for later in (0, 1, 30):
        shown = clocks.facts(clock, EVENT_DAY + timedelta(days=later), immediate=True)
        assert (shown.days_left, shown.urgency) == (None, "immediate")


@pytest.mark.usefixtures("register_tenants", "fixed_now")
async def test_hours_clock_counts_from_the_event(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    clock, steps = await _clock_for(
        owner_engine, store, register_tenants[0], "period_value = 24, period_unit = 'hours'"
    )
    assert clock.due_date == date(2027, 3, 4)
    assert "+ 24 hours" in (clock.explanation_en or "")
    assert ("overdue", "pending") in steps
    assert clocks.facts(clock, date(2027, 3, 5)).urgency == "overdue"
