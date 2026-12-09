"""The PMO agent's portfolio tool: ``get_portfolio``, one row per project of the company.

The rows are the portfolio table's own (``portfolio_rows``), so no figure is computed again.
Each project is a ``P<n>`` id; its name goes in the text block. A figure the company or the user
may not see comes out as its reason (``not_licensed``, ``not_permitted``): without cost rights CPI
is ``not_permitted``, and sorting or filtering by CPI is refused the same way.
"""

from typing import Any, Final

from app.overview.api import PortfolioRow, Unavailable, portfolio_rows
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
    require_cost,
    result,
    text_of,
    tool,
)
from app.pmo_agent.tools.lists import iso_day
from app.tenders.levelling import json_safe


def _figure(value: Any) -> Any:
    return value.unavailable if isinstance(value, Unavailable) else value


def _number(value: Any) -> float | None:
    return None if value is None or isinstance(value, Unavailable) else float(value)


def _waiting(row: PortfolioRow) -> int:
    w = row.waiting
    return w.deadlines + w.mail + w.change_records


def _last(value: float | None, descending: bool) -> tuple[bool, float]:
    """Sort key putting a missing figure after every present one."""
    if value is None:
        return (True, 0.0)
    return (False, -value if descending else value)


async def get_portfolio(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    sort = args.get("sort")
    below = args.get("filter_cpi_below")
    if sort == "cpi" or below is not None:
        require_cost(ctx)
    async with ctx.session_factory(ctx.tenant_id) as session:
        rows = await portfolio_rows(session, ctx.user, ctx.readable)
    if below is not None:
        rows = [r for r in rows if (c := _number(r.cpi)) is not None and c < below]
    if sort == "days_late":  # the most late first
        rows.sort(key=lambda r: (_last(_number(r.days_late), True), r.name))
    elif sort == "spi":  # the worst first
        rows.sort(key=lambda r: (_last(_number(r.spi), False), r.name))
    elif sort == "cpi":
        rows.sort(key=lambda r: (_last(_number(r.cpi), False), r.name))
    elif sort == "waiting":  # the most waiting first
        rows.sort(key=lambda r: (-_waiting(r), r.name))

    gaps: list[str] = []
    if "pmo" not in ctx.readable:
        gaps.append("pmo_not_licensed")
    if "notices_claims" not in ctx.readable:
        gaps.append("notices_not_licensed")
    if not ctx.cost_visible:
        gaps.append("cost_not_permitted")
    shown_rows: list[dict[str, Any]] = []
    texts: list[tuple[str, str | None]] = []
    refs: dict[str, Ref] = {}
    table: list[list[Any]] = []
    for r in rows[: limit_of(args)]:
        key = next_ref(ctx, "P", str(r.project_id))
        w = r.waiting
        row: dict[str, Any] = {
            "id": key,
            "role": r.contract_role,
            "spi": _figure(r.spi),
            "cpi": _figure(r.cpi),
            "days_late": _figure(r.days_late),
            "has_schedule": _figure(r.has_schedule),
            "theirs_received": _figure(r.theirs_received),
            "waiting": {
                "deadlines": w.deadlines,
                "deadlines_week": w.deadlines_week,
                "mail": w.mail,
                "change_records": w.change_records,
                "next_due": iso_day(w.next_due),
            },
        }
        if r.escrow is not None:
            warning = r.escrow.worst_warning
            row["escrow"] = {
                "next_draw_status": r.escrow.next_draw_status,
                "worst_warning": None if warning is None else warning.severity,
            }
        shown_rows.append(row)
        texts.append((key, f"{r.name} ({r.code})" if r.code else r.name))
        refs[key] = Ref("project", text_of(r.name), f"/projects/{r.project_id}/overview")
        table.append(
            [
                key,
                row["days_late"],
                row["spi"],
                row["cpi"],
                w.deadlines,
                w.mail,
                w.change_records,
                row["waiting"]["next_due"],
            ]
        )
    out = result(ctx, {"projects": shown_rows, "total": len(rows), "gaps": gaps}, texts, refs)
    ctx.visuals.append(
        Visual(
            "table",
            json_safe(
                {
                    "title": "portfolio",
                    "columns": [
                        "id",
                        "days_late",
                        "spi",
                        "cpi",
                        "deadlines",
                        "mail",
                        "change_records",
                        "next_due",
                    ],
                    "rows": table,
                }
            ),
        )
    )
    return out


PORTFOLIO_TOOLS: Final[dict[str, PmoTool]] = {
    t.spec.name: t
    for t in (
        tool(
            "get_portfolio",
            "The company's projects, one row each: SPI, CPI, days late against the baseline, "
            "what is waiting (our deadlines, mail to answer, open change records, next due "
            "date) and escrow. Sort by days_late (most late first), spi or cpi (worst first) "
            "or waiting (most first); filter_cpi_below keeps projects whose CPI is lower. CPI "
            "needs cost rights.",
            get_portfolio,
            object_schema(
                {
                    "sort": {"type": "string", "enum": ["days_late", "spi", "cpi", "waiting"]},
                    "filter_cpi_below": {"type": "number"},
                    "limit": LIMIT_SCHEMA,
                }
            ),
        ),
    )
}
