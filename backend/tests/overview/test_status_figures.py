"""The status figures: built from a project overview alone, no database."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from app.overview.api import (
    NOT_LICENSED,
    ChangeRecordCounts,
    CorrespondenceCounts,
    CostBlock,
    DeadlineCounts,
    ProjectOverview,
    SourceHealth,
    StatusCount,
    TrendPoint,
    WatchingCounts,
    days_late,
)
from app.overview.status.figures import INDEX_FLOOR, figure_keys, status_figures
from app.pmo.change_status import CurrencyAmount
from app.pmo.cost_api import CostTotals
from app.pmo.earned_value import EvResult


def _at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=UTC)


def _ev(spi: str | None, cpi: str | None) -> EvResult:
    return EvResult(
        shown=spi is not None,
        reason=None,
        data_date=_at("2026-12-01"),
        pv=None,
        ev=None,
        ac=None,
        spi=Decimal(spi) if spi else None,
        cpi=Decimal(cpi) if cpi else None,
        cpi_reason=None,
        elements_counted=1,
        elements_left_out=0,
        not_in_baseline=0,
    )


def _overview(**blocks: object) -> ProjectOverview:
    base: dict[str, object] = {
        "project_id": uuid.uuid4(),
        "name": "Tower A",
        "contract_role": "employer",
        "as_of": date(2026, 12, 9),
        "finish_trend": NOT_LICENSED,
        "baseline_finish": NOT_LICENSED,
        "earned_value": NOT_LICENSED,
        "cost": NOT_LICENSED,
        "deadlines": NOT_LICENSED,
        "watching": NOT_LICENSED,
        "correspondence": NOT_LICENSED,
        "change_records": NOT_LICENSED,
        "data_health": NOT_LICENSED,
        "links": NOT_LICENSED,
    }
    base.update(blocks)
    return ProjectOverview.model_validate(base)


def _on_time(**blocks: object) -> ProjectOverview:
    return _overview(
        finish_trend=[TrendPoint(data_date=_at("2026-12-01"), finish=_at("2027-01-01"))],
        baseline_finish=_at("2027-01-01"),
        **blocks,
    )


def test_late_when_forecast_after_baseline() -> None:
    overview = _overview(
        finish_trend=[
            TrendPoint(data_date=_at("2026-11-01"), finish=_at("2027-01-05")),
            TrendPoint(data_date=_at("2026-12-01"), finish=_at("2027-01-11")),
        ],
        baseline_finish=_at("2027-01-01"),
        earned_value=_ev("1.00", "1.00"),
    )
    figures = status_figures(overview)
    assert figures["schedule"]["days_late"] == 10
    assert figures["status"] == {"headline": "late", "because": ["days_late"]}
    assert figures["schedule"]["forecast_finish"].startswith("2027-01-11")


def test_at_risk_on_low_spi_and_overdue_letter() -> None:
    overview = _on_time(
        earned_value=_ev("0.90", "1.00"),
        correspondence=CorrespondenceCounts(awaiting_reply=2, overdue=1),
    )
    status = status_figures(overview)["status"]
    assert status == {"headline": "at_risk", "because": ["spi_below_floor", "letters_overdue"]}


def test_on_track() -> None:
    overview = _on_time(
        earned_value=_ev("1.02", "1.02"),
        deadlines=DeadlineCounts(overdue=0, d7=1, d14=2, d30=3),
        correspondence=CorrespondenceCounts(awaiting_reply=0, overdue=0),
    )
    figures = status_figures(overview)
    assert figures["status"] == {"headline": "on_track", "because": []}
    assert figures["rules"] == {"index_floor": str(INDEX_FLOOR), "due_within_days": [7, 30]}
    assert figures["as_of"] == "2026-12-09"
    assert "project" not in figures


def test_index_at_floor_is_not_at_risk() -> None:
    figures = status_figures(_on_time(earned_value=_ev("0.95", "0.95")))
    assert figures["status"]["headline"] == "on_track"


def test_every_reason_listed_in_order() -> None:
    overview = _overview(
        finish_trend=[TrendPoint(data_date=_at("2026-12-01"), finish=_at("2027-02-01"))],
        baseline_finish=_at("2027-01-01"),
        earned_value=_ev("0.80", "0.70"),
        deadlines=DeadlineCounts(overdue=2),
        correspondence=CorrespondenceCounts(awaiting_reply=3, overdue=1),
    )
    status = status_figures(overview)["status"]
    assert status["headline"] == "late"
    assert status["because"] == [
        "days_late",
        "spi_below_floor",
        "cpi_below_floor",
        "notices_overdue",
        "letters_overdue",
    ]


def test_not_licensed_blocks_are_none() -> None:
    figures = status_figures(_overview())
    assert figures["schedule"] is None
    assert figures["contract"] is None
    assert figures["changes"] is None
    assert figures["status"] == {"headline": "not_available", "because": []}
    assert figures["freshness"] == []


def test_contract_block_with_one_half_unavailable() -> None:
    figures = status_figures(
        _overview(
            correspondence=CorrespondenceCounts(awaiting_reply=4, overdue=2),
            deadlines=NOT_LICENSED,
        )
    )
    assert figures["contract"]["deadlines_overdue"] is None
    assert figures["contract"]["letters_overdue"] == 2
    assert figures["contract"]["letters_awaiting_reply"] == 4


def test_contract_counts() -> None:
    figures = status_figures(
        _overview(
            deadlines=DeadlineCounts(overdue=1, d7=2, d14=3, d30=4),
            watching=WatchingCounts(running=1, received=5, late=2),
            correspondence=CorrespondenceCounts(awaiting_reply=6, overdue=0),
        )
    )
    assert figures["contract"] == {
        "deadlines_overdue": 1,
        "deadlines_due_7": 2,
        "deadlines_due_30": 4,
        "their_notices_received": 5,
        "their_notices_late": 2,
        "letters_awaiting_reply": 6,
        "letters_overdue": 0,
    }


def test_no_change_records_is_none() -> None:
    overview = _overview(change_records=ChangeRecordCounts(by_status=[], approved=0, value=[]))
    assert status_figures(overview)["changes"] is None


def test_changes_block_and_json_safety() -> None:
    overview = _overview(
        change_records=ChangeRecordCounts(
            by_status=[StatusCount(status="Approved", count=3), StatusCount(status=None, count=1)],
            approved=3,
            value=[CurrencyAmount(currency="AED", amount=Decimal("1250.50"))],
        )
    )
    changes = status_figures(overview)["changes"]
    assert changes == {
        "records": 4,
        "approved": 3,
        "by_status": [{"status": "Approved", "count": 3}, {"status": None, "count": 1}],
        "approved_value": [{"currency": "AED", "amount": "1250.50"}],
    }


def test_freshness() -> None:
    overview = _on_time(
        earned_value=_ev("1.00", "1.00"),
        data_health=[
            SourceHealth(source="schedule", last_import_at=_at("2026-12-02"), skipped=0),
            SourceHealth(source="cost", last_import_at=None, skipped=None),
        ],
        cost=CostBlock(
            currency="AED",
            totals=CostTotals.model_construct(),
            left_out={},
            as_of={"budget": date(2026, 11, 30), "commitment": None},
        ),
    )
    freshness = status_figures(overview)["freshness"]
    assert {"source": "earned_value", "as_of": "2026-12-01"} in freshness
    assert {"source": "cost_budget", "as_of": "2026-11-30"} in freshness
    assert {"source": "cost_commitment", "as_of": None} in freshness
    assert {"source": "cost", "as_of": None} in freshness
    assert {"source": "schedule", "as_of": "2026-12-02"} in freshness


def test_figure_keys() -> None:
    figures = status_figures(
        _on_time(
            earned_value=_ev("1.00", "1.00"),
            correspondence=CorrespondenceCounts(awaiting_reply=1, overdue=0),
            change_records=ChangeRecordCounts(
                by_status=[StatusCount(status="Open", count=2)], approved=0, value=[]
            ),
        )
    )
    keys = figure_keys(figures)
    assert "schedule.spi" in keys
    assert "contract.letters_overdue" in keys
    assert "changes.by_status.0.count" in keys


def test_figure_keys_skip_null_leaves() -> None:
    figures = {"contract": {"letters_overdue": 0, "their_notices_late": None}, "changes": None}
    assert figure_keys(figures) == {"contract.letters_overdue"}


def test_days_late_helper() -> None:
    base = _at("2027-01-01")
    assert days_late(None, base) is None
    assert days_late(base, None) is None
    assert days_late(_at("2027-01-11"), base) == 10
    assert days_late(_at("2026-12-30"), base) == -2
