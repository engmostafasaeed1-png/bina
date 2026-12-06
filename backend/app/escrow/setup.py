"""Escrow setup: the account, its stages, certificates and typed-in progress, and the screen view.

Every function runs in the caller's tenant session and writes an audit event for each change
(no personal data in it: counts, ids and codes only).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.escrow.errors import EscrowError
from app.escrow.models import (
    EscrowAccount,
    EscrowCertificate,
    EscrowDraw,
    EscrowFile,
    EscrowManualProgress,
    EscrowStage,
)
from app.escrow.money import has_money_data, money
from app.escrow.progress import Expected, NodeProgress, expected_progress
from app.escrow.schemas import (
    AccountIn,
    AccountView,
    CertificateIn,
    CertificateView,
    EscrowView,
    ExpectedView,
    ManualProgressIn,
    MonthPointView,
    NodeView,
    StageIn,
    StageView,
    WarningView,
)
from app.escrow.schemas import (
    MoneyView as MoneyOut,
)
from app.escrow.warnings import RIYADH, step1_warnings
from app.pmo.schedule import latest_update
from app.projects.models import Project

_ACCOUNT_FIELDS = tuple(AccountIn.model_fields)


async def employer_project(session: AsyncSession, project_id: uuid.UUID) -> Project:
    """The project, only when the company is its employer; 404 ``escrow_not_available`` for any
    other contract role (``employer_agent`` included) and for a project that is not there."""
    project = (
        await session.execute(select(Project).where(Project.id == project_id))
    ).scalar_one_or_none()
    if project is None or project.contract_role != "employer":
        raise EscrowError(404, "escrow_not_available")
    return project


async def get_account(session: AsyncSession, project_id: uuid.UUID) -> EscrowAccount | None:
    return (
        await session.execute(select(EscrowAccount).where(EscrowAccount.project_id == project_id))
    ).scalar_one_or_none()


async def require_account(session: AsyncSession, project_id: uuid.UUID) -> EscrowAccount:
    account = await get_account(session, project_id)
    if account is None:
        raise EscrowError(409, "no_account")
    return account


async def save_account(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, body: AccountIn
) -> EscrowAccount:
    """Create the project's escrow account, or change it."""
    account = await get_account(session, project_id)
    created = account is None
    values = body.model_dump()
    if account is None:
        account = EscrowAccount(tenant_id=user.tenant_id, project_id=project_id, **values)
        session.add(account)
    else:
        for name in _ACCOUNT_FIELDS:
            setattr(account, name, values[name])
        account.updated_at = datetime.now(UTC)
    await session.flush()
    await record_event(
        session,
        user,
        "escrow.account_saved",
        "escrow_account",
        str(account.id),
        data={"created": created, "regime": account.regime, "scope_codes": len(body.scope_wbs)},
    )
    return account


async def lock_account(session: AsyncSession, account_id: uuid.UUID) -> None:
    """Take the account row's lock (``FOR UPDATE``) until the transaction ends.

    Draw creation and changes and the stage replacement all take it first, so a stage's release
    cannot change while a draw for it is being created (and the other way round).
    """
    await session.execute(
        select(EscrowAccount.id).where(EscrowAccount.id == account_id).with_for_update()
    )


async def _stages(session: AsyncSession, account_id: uuid.UUID) -> list[EscrowStage]:
    return list(
        (
            await session.execute(
                select(EscrowStage)
                .where(EscrowStage.account_id == account_id)
                .order_by(EscrowStage.position)
            )
        ).scalars()
    )


async def save_stages(
    session: AsyncSession, user: CurrentUser, account: EscrowAccount, stages: list[StageIn]
) -> list[EscrowStage]:
    """Replace the account's stages with ``stages`` (position = place in the list).

    A stage with a draw cannot be removed, and while that draw is not rejected its release
    (kind, share, amount) cannot change; its name, threshold and position can. Positions are
    unique per account and not deferrable, so kept stages first move to positions past every
    other, then to their final ones.
    """
    await lock_account(session, account.id)
    existing = {s.id: s for s in await _stages(session, account.id)}
    given = [s.id for s in stages if s.id is not None]
    if len(set(given)) != len(given) or not set(given) <= existing.keys():
        raise EscrowError(422, "unknown_stage")

    drawn: dict[uuid.UUID, bool] = {}  # stage id -> has a draw that is not rejected
    for stage_id, status in await session.execute(
        select(EscrowDraw.stage_id, EscrowDraw.status).where(EscrowDraw.account_id == account.id)
    ):
        drawn[stage_id] = drawn.get(stage_id, False) or status != "rejected"
    for stage_id, live in drawn.items():
        incoming = next((s for s in stages if s.id == stage_id), None)
        if incoming is None:
            raise EscrowError(409, "stage_has_draw")
        old = existing[stage_id]
        if live and (
            (incoming.release_kind, incoming.release_share_pct, incoming.release_amount)
            != (old.release_kind, old.release_share_pct, old.release_amount)
        ):
            raise EscrowError(409, "stage_has_draw")

    removed = [s for sid, s in existing.items() if sid not in given]
    for stage in removed:
        await session.delete(stage)
    await session.flush()

    top = max((s.position for s in existing.values()), default=0) + len(stages)
    kept = [(i, existing[s.id]) for i, s in enumerate(stages, 1) if s.id is not None]
    for i, stage in kept:
        stage.position = top + i
    await session.flush()

    now = datetime.now(UTC)
    for i, body in enumerate(stages, 1):
        values = body.model_dump(exclude={"id"})
        if body.id is None:
            session.add(
                EscrowStage(tenant_id=user.tenant_id, account_id=account.id, position=i, **values)
            )
            continue
        stage = existing[body.id]
        for name, value in values.items():
            setattr(stage, name, value)
        stage.position = i
        stage.updated_at = now
    await session.flush()

    await record_event(
        session,
        user,
        "escrow.stages_saved",
        "escrow_account",
        str(account.id),
        data={
            "stages": len(stages),
            "added": len(stages) - len(given),
            "removed": len(removed),
        },
    )
    return await _stages(session, account.id)


async def add_certificate(
    session: AsyncSession, user: CurrentUser, account: EscrowAccount, body: CertificateIn
) -> EscrowCertificate:
    if body.file_id is not None:
        file_project = (
            await session.execute(
                select(EscrowFile.project_id).where(EscrowFile.id == body.file_id)
            )
        ).scalar_one_or_none()
        if file_project != account.project_id:
            raise EscrowError(422, "unknown_file")
    certificate = EscrowCertificate(
        tenant_id=user.tenant_id,
        account_id=account.id,
        created_by=user.user_id,
        **body.model_dump(),
    )
    session.add(certificate)
    await session.flush()
    await record_event(
        session,
        user,
        "escrow.certificate_added",
        "escrow_certificate",
        str(certificate.id),
        data={
            "wbs_code": body.wbs_code,
            "certified_pct": str(body.certified_pct),
            "issued_on": body.issued_on.isoformat(),
            "file_id": None if body.file_id is None else str(body.file_id),
        },
    )
    return certificate


async def add_manual_progress(
    session: AsyncSession, user: CurrentUser, account: EscrowAccount, body: ManualProgressIn
) -> EscrowManualProgress:
    """Type in an expected-progress figure; refused (409 ``schedule_exists``) when the project
    has a P6 update, which is then the source."""
    if await latest_update(session, account.project_id) is not None:
        raise EscrowError(409, "schedule_exists")
    row = EscrowManualProgress(
        tenant_id=user.tenant_id,
        account_id=account.id,
        created_by=user.user_id,
        **body.model_dump(),
    )
    session.add(row)
    await session.flush()
    await record_event(
        session,
        user,
        "escrow.manual_progress_added",
        "escrow_manual_progress",
        str(row.id),
        data={
            "wbs_code": body.wbs_code,
            "expected_pct": str(body.expected_pct),
            "as_of": body.as_of.isoformat(),
        },
    )
    return row


def _node(node: NodeProgress) -> NodeView:
    return NodeView(
        wbs_code=node.wbs_code,
        name=node.name,
        expected_pct=node.expected_pct,
        activities=node.activities,
    )


def expected_view(expected: Expected | None) -> ExpectedView:
    """``None`` (no account) is "not available": source ``none``, no nodes."""
    if expected is None:
        return ExpectedView(
            source="none",
            update_id=None,
            data_date=None,
            total=NodeView(wbs_code=None, name="", expected_pct=None, activities=0),
            nodes=[],
            missing_codes=[],
            ambiguous_codes=[],
        )
    return ExpectedView(
        source=expected.source,
        update_id=expected.update_id,
        data_date=expected.data_date,
        total=_node(expected.total),
        nodes=[_node(n) for n in expected.nodes],
        missing_codes=expected.missing_codes,
        ambiguous_codes=expected.ambiguous_codes,
    )


def certificate_view(c: EscrowCertificate) -> CertificateView:
    return CertificateView(
        id=c.id,
        issued_on=c.issued_on,
        issued_by=c.issued_by,
        wbs_code=c.wbs_code,
        certified_pct=c.certified_pct,
        file_id=c.file_id,
        created_at=c.created_at,
    )


async def money_view(session: AsyncSession, account: EscrowAccount) -> MoneyOut | None:
    """The money figures of today (Riyadh); ``None`` while no units, payments or bank lines were
    loaded, so a step-1 account looks as before."""
    if not await has_money_data(session, account.id):
        return None
    view = await money(session, account, datetime.now(RIYADH).date())
    return MoneyOut(
        **{k: v for k, v in vars(view).items() if k != "monthly"},
        monthly=[MonthPointView(**vars(p)) for p in view.monthly],
    )


async def escrow_view(session: AsyncSession, project_id: uuid.UUID) -> EscrowView:
    """The escrow screen of a project; with no account, ``account`` is None and the rest empty."""
    account = await get_account(session, project_id)
    if account is None:
        return EscrowView(
            account=None,
            stages=[],
            expected=expected_view(None),
            certificates=[],
            warnings=[],
            money=None,
        )
    certificates = (
        await session.execute(
            select(EscrowCertificate)
            .where(EscrowCertificate.account_id == account.id)
            .order_by(EscrowCertificate.issued_on.desc(), EscrowCertificate.created_at.desc())
        )
    ).scalars()
    return EscrowView(
        account=AccountView(id=account.id, **{n: getattr(account, n) for n in _ACCOUNT_FIELDS}),
        stages=[
            StageView(
                id=s.id,
                position=s.position,
                name=s.name,
                wbs_code=s.wbs_code,
                threshold_pct=s.threshold_pct,
                release_kind=s.release_kind,
                release_share_pct=s.release_share_pct,
                release_amount=s.release_amount,
            )
            for s in await _stages(session, account.id)
        ],
        expected=expected_view(await expected_progress(session, account)),
        certificates=[certificate_view(c) for c in certificates],
        warnings=[
            WarningView(
                code=w.kind,
                severity=w.severity,
                stage_id=w.stage_id,
                draw_id=w.draw_id,
                figures=w.figures,
            )
            for w in await step1_warnings(session, account)
        ],
        money=await money_view(session, account),
    )
