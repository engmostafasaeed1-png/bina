"""The tenant's index library: series and their monthly values."""

import uuid
from typing import Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.audit import record_event
from app.auth import CurrentUser
from app.escalation.catalogue import CATALOGUE
from app.escalation.errors import EscalationError
from app.escalation.models import EscalationFormulaItem, EscalationIndexValue, EscalationSeries
from app.escalation.schemas import SeriesIn, SeriesView, ValueIn, ValuesSaved, ValueView

MAX_VALUES = 2000


async def get_series(
    session: AsyncSession, series_id: uuid.UUID, *, lock: bool = False
) -> EscalationSeries:
    query = select(EscalationSeries).where(EscalationSeries.id == series_id)
    if lock:
        query = query.with_for_update()
    series = (await session.execute(query)).scalar_one_or_none()
    if series is None:
        raise EscalationError(404, "series_not_found")
    return series


def series_view(series: EscalationSeries) -> SeriesView:
    return SeriesView.model_validate(
        {
            "id": series.id,
            "name_en": series.name_en,
            "name_ar": series.name_ar,
            "country": series.country,
            "source": series.source,
            "unit": series.unit,
            "catalogue_key": series.catalogue_key,
        }
    )


async def list_series(session: AsyncSession) -> list[SeriesView]:
    """Every series of the tenant by English name, with its latest month, value and status."""
    series = (
        (await session.execute(select(EscalationSeries).order_by(EscalationSeries.name_en)))
        .scalars()
        .all()
    )
    latest = (
        await session.execute(
            select(EscalationIndexValue)
            .ext(distinct_on(EscalationIndexValue.series_id))
            .order_by(EscalationIndexValue.series_id, EscalationIndexValue.month.desc())
        )
    ).scalars()
    by_series = {v.series_id: v for v in latest}
    views: list[SeriesView] = []
    for row in series:
        view = series_view(row)
        last = by_series.get(row.id)
        if last is not None:
            view.latest_month = last.month
            view.latest_value = last.value
            view.latest_status = last.status  # type: ignore[assignment]
        views.append(view)
    return views


async def save_series(
    session: AsyncSession, user: CurrentUser, series_id: uuid.UUID | None, body: SeriesIn
) -> EscalationSeries:
    if body.catalogue_key is not None and body.catalogue_key not in {e.key for e in CATALOGUE}:
        raise EscalationError(422, "unknown_catalogue_key")
    taken = select(EscalationSeries.id).where(EscalationSeries.name_en == body.name_en)
    if series_id is not None:
        taken = taken.where(EscalationSeries.id != series_id)
    if (await session.execute(taken)).first() is not None:
        raise EscalationError(409, "series_name_taken")
    if series_id is None:
        series = EscalationSeries(tenant_id=user.tenant_id, created_by=user.user_id)
        session.add(series)
    else:
        series = await get_series(session, series_id, lock=True)
        series.updated_at = func.now()
    series.name_en = body.name_en
    series.name_ar = body.name_ar
    series.country = body.country
    series.source = body.source
    series.unit = body.unit
    series.catalogue_key = body.catalogue_key
    try:
        await session.flush()
    except IntegrityError:  # a concurrent request took the name
        raise EscalationError(409, "series_name_taken") from None
    await record_event(
        session,
        user,
        "escalation.series_saved",
        "escalation_series",
        str(series.id),
        data={"series_id": str(series.id)},
    )
    return series


async def delete_series(session: AsyncSession, user: CurrentUser, series_id: uuid.UUID) -> None:
    series = await get_series(session, series_id, lock=True)
    used = select(EscalationFormulaItem.id).where(EscalationFormulaItem.series_id == series_id)
    if (await session.execute(used.limit(1))).first() is not None:
        raise EscalationError(409, "series_in_use")
    await session.delete(series)
    await session.flush()
    await record_event(
        session,
        user,
        "escalation.series_deleted",
        "escalation_series",
        str(series_id),
        data={"series_id": str(series_id)},
    )


async def list_values(session: AsyncSession, series_id: uuid.UUID) -> list[ValueView]:
    await get_series(session, series_id)
    rows = (
        (
            await session.execute(
                select(EscalationIndexValue)
                .where(EscalationIndexValue.series_id == series_id)
                .order_by(EscalationIndexValue.month)
            )
        )
        .scalars()
        .all()
    )
    return [ValueView.model_validate(r, from_attributes=True) for r in rows]


async def save_values(
    session: AsyncSession,
    user: CurrentUser,
    series_id: uuid.UUID,
    values: list[ValueIn],
    *,
    source: Literal["manual", "csv"],
) -> ValuesSaved:
    """Upsert by month. A provisional value replaced by a different final one keeps the old
    figure in ``provisional_value``; a final value never goes back to provisional (409
    ``already_final``, and then nothing at all is saved). Only rows that change count as
    updated. A CSV carries no note, so it leaves existing notes alone; a manual
    empty note clears one."""
    await get_series(session, series_id, lock=True)
    months = [v.month for v in values]
    if len(set(months)) != len(months):
        raise EscalationError(422, "duplicate_month")
    existing = {
        row.month: row
        for row in (
            await session.execute(
                select(EscalationIndexValue).where(
                    EscalationIndexValue.series_id == series_id,
                    EscalationIndexValue.month.in_(months),
                )
            )
        ).scalars()
    }
    for item in values:
        row = existing.get(item.month)
        if row is not None and row.status == "final" and item.status == "provisional":
            raise EscalationError(409, "already_final")
    created = updated = 0
    for item in values:
        row = existing.get(item.month)
        if row is None:
            session.add(
                EscalationIndexValue(
                    tenant_id=user.tenant_id,
                    series_id=series_id,
                    month=item.month,
                    value=item.value,
                    status=item.status,
                    note=((item.note or "").strip() or None) if source == "manual" else None,
                    updated_by=user.user_id,
                )
            )
            created += 1
            continue
        # A manual note of None keeps the old one; an empty or blank note clears it.
        note = row.note
        if source == "manual" and item.note is not None:
            note = item.note.strip() or None
        if row.value == item.value and row.status == item.status and row.note == note:
            continue
        if row.status == "provisional" and item.status == "final" and row.value != item.value:
            row.provisional_value = row.value
        row.value = item.value
        row.status = item.status
        row.note = note
        row.updated_by = user.user_id
        row.updated_at = func.now()
        updated += 1
    await session.flush()
    await record_event(
        session,
        user,
        "escalation.values_saved" if source == "manual" else "escalation.values_uploaded",
        "escalation_series",
        str(series_id),
        data={"series_id": str(series_id), "created": created, "updated": updated},
    )
    return ValuesSaved(created=created, updated=updated)
