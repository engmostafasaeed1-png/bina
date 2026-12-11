"""The status summary worker job with a fake backend: stored result, the numbers check, the
sections without data, an unreadable answer and a company without AI. No real provider."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import AnswerPart, AskResult
from app.ai.unavailable import AI_NOT_AVAILABLE_CODES
from app.demo.scripted import status_summary_answer
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.overview.status.answer import parse_answer
from app.overview.status.numbers import unmatched
from app.worker.handlers import WorkerContext
from app.worker.main import run_job
from app.worker.queue import ClaimedJob
from tests.escalation.conftest import make_project
from tests.overview.seeding import seed_project

needs_db = pytest.mark.usefixtures("oidc_patched", "own_rows")


@pytest_asyncio.fixture
async def own_rows(pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """The notices rows ``seed_project`` makes go before their projects do."""
    yield
    async with owner_engine.begin() as conn:
        for table in ("clocks", "possible_events", "notice_duties", "registers", "contracts"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": pmo_tenants}
            )


NOT_AVAILABLE = {"en": "Not available.", "ar": "غير متاح.", "available": False}


def _answer(**overrides: Any) -> str:
    body: dict[str, Any] = {
        "headline": {"en": "The project is on track.", "ar": "المشروع على المسار."},
        "schedule_cost": None,
        "contract": None,
        "changes": None,
        "decisions": [],
    }
    body.update(overrides)
    return json.dumps(body, ensure_ascii=False)


def _result(text_: str) -> AskResult:
    return AskResult("answered", [AnswerPart(text_, [])], "fake-model", 1, 1)


async def _run(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    result: AskResult | None,
    *,
    with_schedule: bool = True,
    db_attempts: int = 1,
    arabic_style: str = "msa",
) -> tuple[dict[str, Any], FakeBackend, uuid.UUID]:
    if with_schedule:
        project = await seed_project(owner_engine, tenant, "Tower", date.today())
    else:
        project = await make_project(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        summary = (
            await conn.execute(
                text(
                    "insert into project_status_summaries (tenant_id, project_id, status, "
                    "requested_by, arabic_style) values (:t, :p, 'queued', 'u', :s) returning id"
                ),
                {"t": tenant, "p": project, "s": arabic_style},
            )
        ).scalar_one()
        job_id = (
            await conn.execute(
                text(
                    "insert into jobs (tenant_id, kind, ref_id, status, attempts) "
                    "values (:t, 'status_summary', :r, 'running', :a) returning id"
                ),
                {"t": tenant, "r": summary, "a": db_attempts},
            )
        ).scalar_one()
    backend = FakeBackend(script={} if result is None else {"status_summary": result})
    ctx = WorkerContext(
        store=store,
        backends=FixedBackends(backend),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )
    try:
        await run_job(ClaimedJob(job_id, tenant, "status_summary", summary, 1), ctx)
    except Exception:  # noqa: BLE001  a failing job is recorded by run_job; the test reads the row
        pass
    async with owner_engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    text("select * from project_status_summaries where id = :i"), {"i": summary}
                )
            )
            .mappings()
            .one()
        )
        job_status = (
            await conn.execute(text("select status from jobs where id = :i"), {"i": job_id})
        ).scalar_one()
    return {**row, "job_status": job_status}, backend, summary


@needs_db
async def test_job_stores_done_summary(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    row, backend, summary = await _run(owner_engine, store, pmo_tenants[0], _result(_answer()))
    assert row["status"] == "done"
    assert row["needs_review"] is False
    assert row["sections"]["headline"]["en"] == "The project is on track."
    assert row["sections"]["headline"]["available"] is True
    assert row["headline"] == "late"
    assert row["finished_at"] is not None
    assert row["model"] == "fake-model"
    assert backend.requests[0].documents == []
    assert backend.requests[0].task == "status_summary"
    async with owner_engine.connect() as conn:
        audit = (
            (
                await conn.execute(
                    text(
                        "select data from audit_events "
                        "where action = 'overview.status_summary_written' and tenant_id = :t"
                    ),
                    {"t": pmo_tenants[0]},
                )
            )
            .scalars()
            .all()
        )
    assert audit == [
        {"summary_id": str(summary), "headline": row["headline"], "needs_review": False}
    ]


@needs_db
async def test_unknown_number_needs_review(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    answer = _answer(headline={"en": "SPI 7.77 overall.", "ar": "المؤشر 7.77."})
    row, _, _ = await _run(owner_engine, store, pmo_tenants[0], _result(answer))
    assert row["status"] == "done"
    assert row["needs_review"] is True
    assert "7.77" in row["unmatched"]


@needs_db
async def test_unknown_decision_figure_needs_review(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    answer = _answer(decisions=[{"figure": "schedule.nope", "en": "Decide.", "ar": "قرر."}])
    row, _, _ = await _run(owner_engine, store, pmo_tenants[0], _result(answer))
    assert row["needs_review"] is True
    assert "figure:schedule.nope" in row["unmatched"]
    assert row["sections"]["decisions"] == [
        {"figure": "schedule.nope", "en": "Decide.", "ar": "قرر."}
    ]


@needs_db
async def test_section_without_data_forced_not_available(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    answer = _answer(schedule_cost={"en": "SPI 9.99 is fine.", "ar": "المؤشر 9.99."})
    row, _, _ = await _run(
        owner_engine, store, pmo_tenants[0], _result(answer), with_schedule=False
    )
    assert row["figures"]["schedule"] is None
    assert row["sections"]["schedule_cost"] == NOT_AVAILABLE
    assert "9.99" not in row["unmatched"]
    assert row["needs_review"] is False


@needs_db
async def test_unscripted_fake_backend_writes_a_clean_summary(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    # local runs use the plain fake backend: it must answer in the JSON the job accepts
    row, _, _ = await _run(owner_engine, store, pmo_tenants[0], None)
    assert row["status"] == "done"
    assert row["needs_review"] is False
    assert row["unmatched"] == []


@needs_db
async def test_prose_answer_fails_bad_answer(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    row, _, _ = await _run(
        owner_engine, store, pmo_tenants[0], _result("The project is going well.")
    )
    assert row["status"] == "failed"
    assert row["error_code"] == "bad_answer"
    assert row["sections"] is None
    assert row["finished_at"] is not None


@needs_db
async def test_no_ai_skips(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    code = sorted(AI_NOT_AVAILABLE_CODES)[0]
    result = AskResult("error", [], "", 0, 0, error_code=code)
    row, _, _ = await _run(owner_engine, store, pmo_tenants[0], result)
    assert row["status"] == "skipped"
    assert row["error_code"] == code
    assert row["job_status"] == "skipped"
    assert row["sections"] is None


REALISTIC_FIGURES: dict[str, Any] = {
    "as_of": "2026-12-09",
    "rules": {"index_floor": "0.95", "due_within_days": [7, 30]},
    "status": {"headline": "late", "because": ["days_late", "spi_below_floor"]},
    "schedule": {
        "data_date": "2026-12-01",
        "spi": "0.9234",
        "cpi": "1.0100",
        "baseline_finish": "2027-01-01",
        "forecast_finish": "2027-01-11T00:00:00+00:00",
        "days_late": 10,
    },
    "contract": {
        "deadlines_overdue": 3,
        "deadlines_due_7": 3,
        "deadlines_due_30": 8,
        "their_notices_received": None,
        "their_notices_late": None,
        "letters_awaiting_reply": 1,
        "letters_overdue": 0,
    },
    "changes": {
        "records": 4,
        "approved": 2,
        "by_status": [{"status": "Open", "count": 2}],
        "approved_value": [{"currency": "SAR", "amount": "1250000.0000"}],
    },
    "freshness": [],
}


@needs_db
async def test_realistic_answer_is_not_flagged(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.overview.status.job.status_figures", lambda _: REALISTIC_FIGURES)
    answer = _answer(
        headline={"en": "Late by 10 days.", "ar": "متأخر ١٠ أيام."},
        schedule_cost={
            "en": "SPI 0.92, forecast finish 2027-01-11.",
            "ar": "مؤشر الجدول ٠٫٩٢ والانتهاء المتوقع ٢٠٢٧-٠١-١١.",
        },
        contract={
            "en": "3 deadlines due within 7 days.",
            "ar": "٣ مواعيد تستحق خلال ٧ أيام.",
        },
        changes={"en": "Approved value SAR 1,250,000.", "ar": "القيمة المعتمدة ١٬٢٥٠٬٠٠٠ ريال."},
        decisions=[{"figure": "contract.deadlines_due_7", "en": "Act.", "ar": "تصرف."}],
    )
    row, _, _ = await _run(
        owner_engine, store, pmo_tenants[0], _result(answer), with_schedule=False
    )
    assert row["status"] == "done"
    assert row["unmatched"] == []
    assert row["needs_review"] is False


@needs_db
async def test_wrong_count_is_flagged(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5 overdue where the figure is 3: no date part rescues it."""
    monkeypatch.setattr("app.overview.status.job.status_figures", lambda _: REALISTIC_FIGURES)
    answer = _answer(contract={"en": "5 overdue.", "ar": "٥ متأخرة."})
    row, _, _ = await _run(
        owner_engine, store, pmo_tenants[0], _result(answer), with_schedule=False
    )
    assert row["needs_review"] is True
    assert row["unmatched"] == ["5"]


def test_demo_answer_parses() -> None:
    figures: dict[str, Any] = {
        "as_of": "2026-12-09",
        "rules": {"index_floor": "0.95", "due_within_days": [7, 30]},
        "status": {"headline": "at_risk", "because": ["spi_below_floor", "letters_overdue"]},
        "schedule": {
            "data_date": "2026-12-01",
            "spi": "0.90",
            "cpi": "1.00",
            "baseline_finish": "2027-01-01",
            "forecast_finish": "2027-01-01",
            "days_late": 0,
        },
        "contract": {
            "deadlines_overdue": 0,
            "deadlines_due_7": 1,
            "deadlines_due_30": 3,
            "their_notices_received": None,
            "their_notices_late": None,
            "letters_awaiting_reply": 2,
            "letters_overdue": 1,
        },
        "changes": None,
        "freshness": [],
    }
    answer = parse_answer(status_summary_answer(json.dumps(figures)))
    assert answer is not None
    assert answer.sections["changes"] is None
    assert len(answer.decisions) == 1
    assert answer.decisions[0].figure == "status.because.0"
    texts = [s[lang] for s in answer.sections.values() if s for lang in ("en", "ar")]
    texts += [t for d in answer.decisions for t in (d.en, d.ar)]
    assert unmatched(texts, figures) == []


@needs_db
async def test_stale_attempt_writes_nothing(
    owner_engine: AsyncEngine, store: ObjectStore, pmo_tenants: list[uuid.UUID]
) -> None:
    """The job runs as attempt 2 in the queue; the worker holding attempt 1 lost its lease, so
    neither its result nor its failure may touch the row."""
    row, _, _ = await _run(owner_engine, store, pmo_tenants[0], _result(_answer()), db_attempts=2)
    assert row["status"] == "running" and row["sections"] is None
    row, _, _ = await _run(owner_engine, store, pmo_tenants[0], _result("prose"), db_attempts=2)
    assert row["status"] == "running" and row["error_code"] is None
    code = sorted(AI_NOT_AVAILABLE_CODES)[0]
    row, _, _ = await _run(
        owner_engine,
        store,
        pmo_tenants[0],
        AskResult("error", [], "", 0, 0, error_code=code),
        db_attempts=2,
    )
    assert row["status"] == "running" and row["error_code"] is None


@needs_db
@pytest.mark.parametrize(
    ("style", "said", "not_said"),
    [
        ("msa", "Modern Standard Arabic", "dialect"),
        ("saudi", "Saudi dialect", "Egyptian"),
        ("egyptian", "Egyptian dialect", "Saudi dialect"),
    ],
)
async def test_job_asks_for_the_rows_arabic_style(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
    style: str,
    said: str,
    not_said: str,
) -> None:
    row, backend, _ = await _run(
        owner_engine, store, pmo_tenants[0], _result(_answer()), arabic_style=style
    )
    assert row["status"] == "done"
    assert row["arabic_style"] == style
    instructions = backend.requests[0].instructions
    assert said in instructions and not_said not in instructions
