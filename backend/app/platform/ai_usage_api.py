"""Token use (platform owner only): what the AI calls used and cost, by day, company, job or
provider, and the calls themselves.

Company and platform code share one database role, so the ``Owner`` dependency on both routes
is the only thing keeping a company user away from every company's usage.

``GET /platform/ai/usage`` answers ``{month, totals, rows}``: the filtered calls of one UTC
calendar month (``month=YYYY-MM``, default the current month) grouped by ``group``:

- ``day`` (default): key and label ``YYYY-MM-DD`` (UTC), only days that have calls, ascending;
- ``company``: key the company id, label its name (the id when the company no longer exists);
- ``job``: key and label the job;
- ``provider``: key ``<provider>|<model>``, label ``<provider> · <model>``.

Rows other than days are sorted by estimated cost, highest first, then by key. ``totals`` and
every row carry ``calls``, ``input_tokens``, ``output_tokens``, ``total_tokens`` and
``usd_estimate``: a decimal string (never a float), an estimate. The totals are summed in the
same statement over the same grouped rows, so they equal the sum of the rows.

``GET /platform/ai/usage/calls`` lists the same filtered calls, newest first, ``limit`` (1-200,
default 50) at a time from ``offset``, with ``total`` the number of filtered calls.

Every filter is a bound parameter; the only text put into the SQL is fixed in this file. Read
only: nothing is written and no event is recorded. A usage row holds no key, address or
document text.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text

from app.ai.jobs import Job
from app.platform.ai_common import Owner, open_session

router = APIRouter(prefix="/platform/ai/usage", tags=["platform"])

Group = Literal["day", "company", "job", "provider"]

MonthParam = Annotated[str | None, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
TenantParam = Annotated[uuid.UUID | None, Query()]
JobParam = Annotated[Job | None, Query()]
ProviderParam = Annotated[str | None, Query(max_length=200)]

# Years the month filter accepts (the next month must still be a valid date).
MIN_YEAR, MAX_YEAR = 2000, 9998

_DAY = "(u.created_at at time zone 'utc')::date"

# The columns of each grouping: (key, label, group by, order by). Fixed text, never user input.
_GROUPS: Final[dict[str, tuple[str, str, str, str]]] = {
    "day": (f"to_char({_DAY}, 'YYYY-MM-DD')", f"to_char({_DAY}, 'YYYY-MM-DD')", _DAY, _DAY),
    "company": (
        "u.tenant_id::text",
        "coalesce(t.name, u.tenant_id::text)",
        "u.tenant_id, t.name",
        "usd_estimate desc, key",
    ),
    "job": ("u.job", "u.job", "u.job", "usd_estimate desc, key"),
    "provider": (
        "u.provider || '|' || u.model",
        "u.provider || ' · ' || u.model",
        "u.provider, u.model",
        "usd_estimate desc, key",
    ),
}


class Totals(BaseModel):
    calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    usd_estimate: str  # a decimal string: an estimate, never a float


class UsageRow(Totals):
    key: str
    label: str


class UsageView(BaseModel):
    month: str
    totals: Totals
    rows: list[UsageRow]


class CallView(BaseModel):
    at: datetime
    tenant_id: uuid.UUID
    tenant_name: str | None  # None when the company no longer exists
    job: str
    task: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    usd_estimate: str
    outcome: str


class CallsView(BaseModel):
    total: int
    items: list[CallView]


def _month_range(month: str | None) -> tuple[str, datetime, datetime]:
    """The month as ``YYYY-MM`` and its UTC bounds: from the first day 00:00 (included) to the
    first day of the next month 00:00 (excluded)."""
    if month is None:
        now = datetime.now(UTC)
        year, number = now.year, now.month
    else:
        year, number = int(month[:4]), int(month[5:])
        if not MIN_YEAR <= year <= MAX_YEAR:
            raise HTTPException(status_code=422, detail="The year must be 2000 to 9998.")
    start = datetime(year, number, 1, tzinfo=UTC)
    end = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=UTC)
    return f"{year:04d}-{number:02d}", start, end


def _filters(
    start: datetime,
    end: datetime,
    tenant_id: uuid.UUID | None,
    job: str | None,
    provider: str | None,
) -> tuple[str, dict[str, Any]]:
    """The where clause (fixed text) and its bound parameters."""
    conditions = ["u.created_at >= :start", "u.created_at < :end"]
    params: dict[str, Any] = {"start": start, "end": end}
    if tenant_id is not None:
        conditions.append("u.tenant_id = :tenant_id")
        params["tenant_id"] = tenant_id
    if job is not None:
        conditions.append("u.job = :job")
        params["job"] = job
    if provider is not None:
        conditions.append("u.provider = :provider")
        params["provider"] = provider
    return " and ".join(conditions), params


def _usd(value: Decimal | None) -> str:
    return f"{(value if value is not None else Decimal(0)):f}"


def _totals(calls: int, tokens_in: int, tokens_out: int, usd: Decimal | None) -> Totals:
    return Totals(
        calls=calls,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        total_tokens=tokens_in + tokens_out,
        usd_estimate=_usd(usd),
    )


@router.get("")
async def read_usage(
    user: Owner,
    month: MonthParam = None,
    tenant_id: TenantParam = None,
    job: JobParam = None,
    provider: ProviderParam = None,
    group: Group = "day",
) -> UsageView:
    label, start, end = _month_range(month)
    where, params = _filters(start, end, tenant_id, job, provider)
    key, name, by, order = _GROUPS[group]
    # Grouped in SQL; the totals are window sums over the same grouped rows, in the same
    # statement, so they equal the sum of the rows whatever else is being recorded.
    sql = text(
        f"select {key} as key, {name} as label, count(*) as calls, "
        "coalesce(sum(u.input_tokens), 0)::bigint as input_tokens, "
        "coalesce(sum(u.output_tokens), 0)::bigint as output_tokens, "
        "coalesce(sum(u.usd_estimate), 0) as usd_estimate, "
        "(sum(count(*)) over ())::bigint as t_calls, "
        "(sum(sum(u.input_tokens)) over ())::bigint as t_in, "
        "(sum(sum(u.output_tokens)) over ())::bigint as t_out, "
        "sum(sum(u.usd_estimate)) over () as t_usd "
        "from ai_usage u left join tenants t on t.id = u.tenant_id "
        f"where {where} group by {by} order by {order}"
    )
    async with open_session() as session, session.begin():
        result = (await session.execute(sql, params)).all()
    rows = [
        UsageRow(
            key=r.key,
            label=r.label,
            **_totals(r.calls, r.input_tokens, r.output_tokens, r.usd_estimate).model_dump(),
        )
        for r in result
    ]
    totals = (
        _totals(result[0].t_calls, result[0].t_in, result[0].t_out, result[0].t_usd)
        if result
        else _totals(0, 0, 0, Decimal("0.000000"))
    )
    return UsageView(month=label, totals=totals, rows=rows)


@router.get("/calls")
async def read_calls(
    user: Owner,
    month: MonthParam = None,
    tenant_id: TenantParam = None,
    job: JobParam = None,
    provider: ProviderParam = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CallsView:
    _, start, end = _month_range(month)
    where, params = _filters(start, end, tenant_id, job, provider)
    count_sql = text(f"select count(*) from ai_usage u where {where}")
    page_sql = text(
        "select u.created_at, u.tenant_id, t.name as tenant_name, u.job, u.task, u.provider, "
        "u.model, u.input_tokens, u.output_tokens, u.usd_estimate, u.outcome "
        "from ai_usage u left join tenants t on t.id = u.tenant_id "
        f"where {where} order by u.created_at desc, u.id desc limit :limit offset :offset"
    )
    page_params = {**params, "limit": limit, "offset": offset}
    async with open_session() as session:
        # One snapshot for the count and the page, so ``total`` matches the rows.
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        total = int(await session.scalar(count_sql, params) or 0)
        page = (await session.execute(page_sql, page_params)).all()
    return CallsView(
        total=total,
        items=[
            CallView(
                at=r.created_at,
                tenant_id=r.tenant_id,
                tenant_name=r.tenant_name,
                job=r.job,
                task=r.task,
                provider=r.provider,
                model=r.model,
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
                usd_estimate=_usd(r.usd_estimate),
                outcome=r.outcome,
            )
            for r in page
        ],
    )
