"""Accepting an uploaded licence file. Every upload, accepted or refused, is audited."""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.config import Settings
from app.db import tenant_session
from app.licensing.envelope import LicenceFileError, decode
from app.licensing.keys import trusted_keys
from app.licensing.models import Licence
from app.licensing.payload import LicencePayload, parse_payload
from app.licensing.state import load_state


@dataclass(frozen=True)
class AcceptedLicence:
    row_id: uuid.UUID
    payload: LicencePayload
    warnings: list[str]
    pending: bool  # starts after today: accepted, but not yet the current licence


async def audit_refusal(user: CurrentUser, code: str, licence_id: str | None) -> None:
    # Its own transaction: the caller's rolls back with the error, the refusal must stay.
    data: dict[str, str] = {"code": code}
    if licence_id is not None:
        data["licence_id"] = licence_id
    async with tenant_session(user.tenant_id) as session:
        await record_event(
            session,
            user,
            action="licence.refused",
            target_type="licence",
            target_id=licence_id or "unparsed",
            outcome="refused",
            data=data,
        )


async def accept_licence(
    session: AsyncSession, user: CurrentUser, text: str, settings: Settings
) -> AcceptedLicence:
    """Verify and store a licence file for the user's tenant (``session`` is that tenant's).

    Raises ``LicenceFileError`` (after auditing ``licence.refused``) with a code from
    ``envelope``/``payload`` or ``wrong_tenant``, ``wrong_edition``, ``not_newer``,
    ``duplicate_licence_id``.
    """
    # One upload per tenant at a time: the "newer than every stored licence" check must not race.
    await session.execute(
        sql("select pg_advisory_xact_lock(hashtextextended(:t, 0))"), {"t": str(user.tenant_id)}
    )
    licence_id: str | None = None
    try:
        key_id, raw = decode(text, trusted_keys())
        payload, warnings = parse_payload(raw)
        licence_id = payload.licence_id
        if payload.tenant_id != user.tenant_id:
            raise LicenceFileError("wrong_tenant")
        if payload.edition != settings.edition:
            raise LicenceFileError("wrong_edition")
        newest = await session.scalar(
            select(func.max(Licence.issued_at)).where(Licence.tenant_id == user.tenant_id)
        )
        if newest is not None and payload.issued_at <= newest:
            raise LicenceFileError("not_newer")
        same_id = await session.scalar(
            select(func.count())
            .select_from(Licence)
            .where(Licence.tenant_id == user.tenant_id, Licence.licence_id == licence_id)
        )
        if same_id:
            raise LicenceFileError("duplicate_licence_id")
    except LicenceFileError as exc:
        await audit_refusal(user, exc.code, licence_id)
        raise

    row = Licence(
        tenant_id=user.tenant_id,
        licence_id=payload.licence_id,
        key_id=key_id,
        file_text=text,
        issued_at=payload.issued_at,
        starts_on=payload.starts_on,
        ends_on=payload.ends_on,
        seat_mode=payload.seat_mode,
        accepted_by=user.user_id,
    )
    session.add(row)
    await session.flush()
    await record_event(
        session,
        user,
        action="licence.accepted",
        target_type="licence",
        target_id=payload.licence_id,
        data={"licence_id": payload.licence_id, "warnings": warnings},
    )
    entitlements, _ = await load_state(session, user.tenant_id)
    pending = any(p.row_id == row.id for p in entitlements.pending)
    return AcceptedLicence(row_id=row.id, payload=payload, warnings=warnings, pending=pending)
