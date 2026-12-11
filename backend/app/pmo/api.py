"""The PMO API: settings, import uploads, the import list and one import.

``router`` is the one PMO router and carries the one licence guard, ``module_guard("pmo")``.
Every other PMO router (settings here, the schedule, mail, Unifier, cost and link routers of
later tasks) has no guard of its own and is included into it; ``create_app`` registers only
``router``. A second guard would run twice, and a router registered beside it would run none.
"""

import uuid
from collections.abc import Callable, Coroutine, Sequence
from datetime import date, datetime
from typing import Annotated, Any, ClassVar, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)
from sqlalchemy import ColumnElement, Date, Row, func, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.intake import discard_object
from app.documents.router import SizeLimitedRoute, get_object_store
from app.documents.storage import ObjectStore
from app.escrow import importer as _escrow_importer  # noqa: F401  (registers the importer)
from app.licensing import state as licence_state
from app.licensing.catalogue import ModuleKey
from app.licensing.enforce import (
    LicenceDenied,
    any_module_guard,
    licence_denied_handler,
    module_guard,
)
from app.pmo import cost, uploads
from app.pmo.cost_api import cost_router
from app.pmo.links_api import links_router
from app.pmo.mail_api import mail_router
from app.pmo.models import RUNNING, PmoImport, PmoImportFile, PmoLink, PmoMapping, SourceKind
from app.pmo.reasons import MESSAGES, PmoError
from app.pmo.schedule_api import schedule_router
from app.pmo.settings import ensure_project, settings_router
from app.pmo.sources.mapping import missing_required
from app.pmo.sources.profiles import (
    ENUM_VALUES,
    DateOrder,
    FieldType,
    IdentityMode,
    Profile,
    get_profile,
    load_profiles,
)
from app.pmo.sources.tabular import normalize_header
from app.pmo.unifier_api import unifier_router
from app.roles import (
    CAN_READ,
    CAN_UPLOAD,
    ForbiddenError,
    forbidden_handler,
    holds_any,
    require_roles,
)
from app.tenants.settings import get_work_settings
from app.worker.ai_jobs import shown_status
from app.worker.queue import enqueue

SOURCE_KINDS: tuple[SourceKind, ...] = (
    "p6_xer",
    "p6_xml",
    "aconex",
    "unifier",
    "erp",
    "escrow",
)
# The schedule imports the off-plan escrow module may use without the ``pmo`` licence.
P6_KINDS = frozenset({"p6_xer", "p6_xml"})
LIST_LIMIT = 200

router = APIRouter(tags=["pmo"], dependencies=[Depends(module_guard("pmo"))])


async def pmo_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """A refused PMO request answers ``{"detail", "code"}`` (plus extras such as the id of the
    import that already holds the file)."""
    assert isinstance(exc, PmoError)
    return JSONResponse(status_code=exc.status, content=exc.body())


class ImportUploadRoute(SizeLimitedRoute):
    """Everything that can refuse the request is checked before Starlette spools the body.

    Dependencies run only after the multipart body is parsed (up to 512 MB written to disk), so
    this wrapper verifies the token, the licence (module, read-only, seat) and the upload role
    itself, answering the same 401 / 403 bodies as the dependencies, then the size checks of
    ``SizeLimitedRoute``. A refused request never reads its body.
    """

    max_bytes: ClassVar[int] = uploads.IMPORT_MAX_BYTES
    too_large_message: ClassVar[str] = MESSAGES["too_large"]

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        size_checked = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                user = await current_user(request.headers.get("authorization"))
                await any_module_guard("pmo", "offplan_escrow")(request, user)
                await require_roles(*CAN_UPLOAD)(request, user)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            except LicenceDenied as exc:
                return await licence_denied_handler(request, exc)
            except ForbiddenError as exc:
                return await forbidden_handler(request, exc)
            return await size_checked(request)

        return handler


upload_router = APIRouter(tags=["pmo"], route_class=ImportUploadRoute)
# Listing and reading an import: a tenant licensed for escrow only polls its P6 upload with these.
import_read_router = APIRouter(tags=["pmo"])


def text_encoding(name: str | None) -> str | None:
    """``auto`` or the name of a text codec, lower case; ``ValueError`` otherwise. ``rot13``,
    ``hex`` and the like are codecs but not text encodings: a file cannot be opened with them."""
    if name is None:
        return None
    value = name.strip().lower()
    if value != "auto":
        try:
            "".encode(value)
        except LookupError:
            raise ValueError("not a text encoding") from None
    return value


class ImportOptions(BaseModel):
    """What a user can say about an import beyond the file; every field is optional.

    Which ones matter depends on the source: Tasks 2-8 read them from ``pmo_imports.options``.
    """

    model_config = ConfigDict(extra="forbid")

    profile_key: str | None = None
    record_kind: str | None = None
    as_of_date: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    data_date: date | None = None
    is_baseline: bool | None = None
    p6_project_code: str | None = None
    encoding: Annotated[str | None, AfterValidator(text_encoding)] = None
    bp_type: Annotated[str | None, StringConstraints(max_length=100)] = None
    bp_category: Literal["change_order", "variation", "rfi", "other"] | None = None
    sheet_name: str | None = None
    date_order: DateOrder | None = None  # overrides the profile's for dates that fit both


def parse_options(raw: dict[str, str | None]) -> ImportOptions:
    """Validate the option form fields (blank means not given); 422 ``invalid_option``."""
    given = {k: v.strip() for k, v in raw.items() if v is not None and v.strip()}
    try:
        return ImportOptions.model_validate(given)
    except ValidationError as exc:
        names = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        raise PmoError(
            422, "invalid_option", f"{MESSAGES['invalid_option']} ({', '.join(names)})"
        ) from None


class FileView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    role: str
    filename: str
    size_bytes: int
    sha256: str
    active: bool


class ImportSummary(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    source_kind: str
    profile_key: str | None
    status: str
    error_code: str | None
    counts: dict[str, int] | None
    created_by: str
    created_at: datetime
    finished_at: datetime | None
    # The names of the import's files, the primary file first (the history table shows them).
    filenames: list[str] = Field(default_factory=list)


class SourceSync(BaseModel):
    """One source's latest import (whatever its outcome) and when one last finished ``done``."""

    last: ImportSummary
    last_done_at: datetime | None


class ImportsSummaryView(BaseModel):
    last: ImportSummary | None
    # The day of the newest import in the company's time zone (the history's dates are too).
    last_day: date | None = None
    failed: int
    links_proposed: int
    # Per source kind that has any import: its latest, and its last successful finish.
    by_source: dict[str, SourceSync] = Field(default_factory=dict)


class ImportView(ImportSummary):
    options: dict[str, Any]
    report: dict[str, Any] | None
    mapping_proposal: dict[str, Any] | None
    result_ref: uuid.UUID | None
    files: list[FileView]


class ImportCreated(BaseModel):
    import_id: uuid.UUID


async def _check_erp_upload(
    user: CurrentUser, project_id: uuid.UUID, options: ImportOptions
) -> None:
    """Refuse, before any file is stored, an ERP import that cannot run: 409 when the project's
    currency or ERP system is not set, 422 for a profile of another system, a period missing or
    backwards, or a record kind the generic profile cannot take."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        settings = await cost.erp_settings(session, project_id)
    problem = cost.import_problem(
        get_profile(options.profile_key or ""),
        settings,
        record_kind=options.record_kind,
        period_start=options.period_start,
        period_end=options.period_end,
    )
    if problem == "invalid_option":
        raise PmoError(
            422, "invalid_option", f"{MESSAGES['invalid_option']} (profile_key, record_kind)"
        )
    if problem is not None:
        raise PmoError(409 if problem == "pmo_settings_incomplete" else 422, problem)


async def _require_licence(session: AsyncSession, user: CurrentUser, module: ModuleKey) -> None:
    """403 ``module_not_licensed`` unless the company is licensed for ``module``: the routes of
    an import accept ``pmo`` or ``offplan_escrow``, and each kind of import needs its own."""
    ent = await licence_state.load_entitlements(session, user.tenant_id)
    if module not in ent.licensed:
        raise LicenceDenied("module_not_licensed")


@upload_router.post("/projects/{project_id}/pmo/imports", status_code=202)
async def create_import(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
    store: Annotated[ObjectStore, Depends(get_object_store)],
    source_kind: Annotated[str, Form()],
    file: Annotated[UploadFile | None, File()] = None,
    attachments: Annotated[UploadFile | None, File()] = None,
    profile_key: Annotated[str | None, Form()] = None,
    record_kind: Annotated[str | None, Form()] = None,
    as_of_date: Annotated[str | None, Form()] = None,
    period_start: Annotated[str | None, Form()] = None,
    period_end: Annotated[str | None, Form()] = None,
    data_date: Annotated[str | None, Form()] = None,
    is_baseline: Annotated[str | None, Form()] = None,
    p6_project_code: Annotated[str | None, Form()] = None,
    encoding: Annotated[str | None, Form()] = None,
    bp_type: Annotated[str | None, Form()] = None,
    bp_category: Annotated[str | None, Form()] = None,
    sheet_name: Annotated[str | None, Form()] = None,
    date_order: Annotated[str | None, Form()] = None,
) -> ImportCreated:
    """Store the file(s) and queue the import. The answer is 202 with the id to poll."""
    if source_kind not in SOURCE_KINDS:
        raise PmoError(422, "invalid_source_kind")
    kind: SourceKind = source_kind  # narrowed by the check above
    if kind not in P6_KINDS:  # the route guard let either licence in: P6 files need neither alone
        # An escrow file needs the escrow licence even when ``pmo`` is licensed; every other
        # kind needs ``pmo``.
        async with tenant_session(user.tenant_id) as session:
            await _require_licence(session, user, "offplan_escrow" if kind == "escrow" else "pmo")
    options = parse_options(
        {
            "profile_key": profile_key,
            "record_kind": record_kind,
            "as_of_date": as_of_date,
            "period_start": period_start,
            "period_end": period_end,
            "data_date": data_date,
            "is_baseline": is_baseline,
            "p6_project_code": p6_project_code,
            "encoding": encoding,
            "bp_type": bp_type,
            "bp_category": bp_category,
            "sheet_name": sheet_name,
            "date_order": date_order,
        }
    )
    planned = await uploads.plan_files(kind, file, attachments)
    if kind == "unifier" and options.bp_type is None:  # the records' process type names them
        raise PmoError(422, "bp_type_required")
    if kind == "erp":
        await _check_erp_upload(user, project_id, options)
    if kind == "escrow":
        profile = get_profile(options.profile_key or "")
        if profile is None or profile.system != "escrow":
            raise PmoError(422, "invalid_option", f"{MESSAGES['invalid_option']} (profile_key)")
    import_id = uuid.uuid4()
    stored: list[str] = []
    try:
        async with tenant_session(user.tenant_id) as session:
            await ensure_project(session, project_id)
            session.add(
                PmoImport(
                    id=import_id,
                    tenant_id=user.tenant_id,
                    project_id=project_id,
                    source_kind=kind,
                    profile_key=options.profile_key,
                    options=options.model_dump(mode="json", exclude_none=True),
                    created_by=user.user_id,
                )
            )
            await session.flush()
            for role, upload in planned:
                row = await uploads.store_upload(
                    session, store, user, project_id, import_id, role, upload
                )
                stored.append(row.storage_key)
            await enqueue(session, user.tenant_id, "pmo_import", import_id)
            await record_event(
                session,
                user,
                action="pmo.import.created",
                target_type="pmo_import",
                target_id=str(import_id),
                data={
                    "source_kind": kind,
                    "project_id": str(project_id),
                    "files": [
                        {"role": r, "filename": u.filename, "size_bytes": u.size}
                        for r, u in planned
                    ],
                },
            )
    except BaseException:
        for key in stored:  # a refusal, or the commit failed after the objects were stored
            await discard_object(store, key)
        raise
    return ImportCreated(import_id=import_id)


_IMPORT_COLUMNS = (
    PmoImport.id,
    PmoImport.project_id,
    PmoImport.source_kind,
    PmoImport.profile_key,
    PmoImport.status,
    PmoImport.error_code,
    PmoImport.report["counts"].label("counts"),
    PmoImport.created_by,
    PmoImport.created_at,
    PmoImport.finished_at,
)


async def _import_summaries(
    session: AsyncSession, found: Sequence[Row[Any]], shown: Sequence[tuple[str, str | None]]
) -> list[ImportSummary]:
    """The rows as summaries, with the shown status of each and the names of its files."""
    filenames: dict[uuid.UUID, list[str]] = {}
    if found:
        for f in await session.execute(
            select(PmoImportFile.import_id, PmoImportFile.filename)
            .where(PmoImportFile.import_id.in_([r.id for r in found]))
            .order_by(PmoImportFile.import_id, PmoImportFile.role.desc())
        ):
            filenames.setdefault(f.import_id, []).append(f.filename)
    return [
        ImportSummary(
            id=r.id,
            project_id=r.project_id,
            source_kind=r.source_kind,
            profile_key=r.profile_key,
            status=status,
            error_code=error_code,
            counts=r.counts,
            created_by=r.created_by,
            created_at=r.created_at,
            finished_at=r.finished_at,
            filenames=filenames.get(r.id, []),
        )
        for r, (status, error_code) in zip(found, shown, strict=True)
    ]


async def _shown(session: AsyncSession, found: Sequence[Row[Any]]) -> list[tuple[str, str | None]]:
    # One job lookup per row still running; shown_status has no batch form.
    return [
        await shown_status(session, "pmo_import", r.id, r.status, r.error_code, RUNNING)
        for r in found
    ]


def _may_show(status: str) -> tuple[str, ...]:
    """The stored statuses of the rows that can show ``status``."""
    return ("failed", *RUNNING) if status == "failed" else (status,)


@import_read_router.get("/projects/{project_id}/pmo/imports")
async def list_imports(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    limit: Annotated[int, Query(ge=1, le=LIST_LIMIT)] = 50,
    status: Annotated[str | None, Query(max_length=40)] = None,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: date | None = None,
) -> list[ImportSummary]:
    """The project's imports, newest first, without their reports (counts only).

    ``status`` is the status a user sees (a running import whose job died shows ``failed``), so
    it is applied after the rows are read; ``from`` / ``to`` are inclusive dates of
    ``created_at`` in the company's time zone.
    """
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        tz, _ = await get_work_settings(session, user.tenant_id)
        created_on = func.timezone(tz.key, PmoImport.created_at).cast(Date)
        query = (
            select(*_IMPORT_COLUMNS)
            .where(PmoImport.project_id == project_id)
            .order_by(PmoImport.created_at.desc(), PmoImport.id)
        )
        if from_ is not None:
            query = query.where(created_on >= from_)
        if to is not None:
            query = query.where(created_on <= to)
        if status is not None:
            # A row shows its stored status, except a running one whose job died: it shows
            # failed. So only rows stored with that status (and, for failed, running ones) can.
            query = query.where(PmoImport.status.in_(_may_show(status)))
        if status is None or not set(_may_show(status)) & set(RUNNING):
            # Every row read shows its stored status: the database applies the limit.
            found = (await session.execute(query.limit(limit))).all()
            shown = await _shown(session, found)
        else:
            every = (await session.execute(query)).all()
            kept = [
                (r, s)
                for r, s in zip(every, await _shown(session, every), strict=True)
                if s[0] == status
            ][:limit]
            found = [r for r, _ in kept]
            shown = [s for _, s in kept]
        return await _import_summaries(session, found, shown)


@router.get("/projects/{project_id}/pmo/imports/summary")
async def imports_summary(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: date | None = None,
) -> ImportsSummaryView:
    """The newest import, how many of the project's imports show ``failed``, and the number of
    proposed links waiting for a decision.

    ``from`` / ``to`` (inclusive dates of ``created_at`` in the company's time zone) narrow only
    the failed count, as they narrow the list the Failed card opens."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        tz, _ = await get_work_settings(session, user.tenant_id)
        newest_first = (PmoImport.created_at.desc(), PmoImport.id)
        of_project = PmoImport.project_id == project_id
        first = (
            await session.execute(
                select(*_IMPORT_COLUMNS).where(of_project).order_by(*newest_first).limit(1)
            )
        ).all()
        newest = await _import_summaries(session, first, await _shown(session, first))
        last = newest[0] if newest else None
        # Each source kind's latest import (whatever it shows), newest first.
        latest_rows = sorted(
            (
                await session.execute(
                    select(*_IMPORT_COLUMNS)
                    .where(of_project)
                    .ext(distinct_on(PmoImport.source_kind))
                    .order_by(PmoImport.source_kind, *newest_first)
                )
            ).all(),
            key=lambda r: r.id,
        )
        latest_rows.sort(key=lambda r: r.created_at, reverse=True)
        latest = await _import_summaries(session, latest_rows, await _shown(session, latest_rows))
        # A row shows "done" only when stored "done": each kind's newest of those is its last
        # successful import.
        done_at = {
            r.source_kind: r.finished_at or r.created_at
            for r in await session.execute(
                select(PmoImport.source_kind, PmoImport.finished_at, PmoImport.created_at)
                .where(of_project, PmoImport.status == "done")
                .ext(distinct_on(PmoImport.source_kind))
                .order_by(PmoImport.source_kind, *newest_first)
            )
        }
        by_source = {
            s.source_kind: SourceSync(last=s, last_done_at=done_at.get(s.source_kind))
            for s in latest
        }
        # Failed: the rows stored failed, and the running ones whose job died.
        created_on = func.timezone(tz.key, PmoImport.created_at).cast(Date)
        dated: list[ColumnElement[bool]] = [of_project]
        if from_ is not None:
            dated.append(created_on >= from_)
        if to is not None:
            dated.append(created_on <= to)
        stored_failed = (
            await session.execute(
                select(func.count())
                .select_from(PmoImport)
                .where(*dated, PmoImport.status == "failed")
            )
        ).scalar_one()
        running = (
            await session.execute(
                select(*_IMPORT_COLUMNS).where(*dated, PmoImport.status.in_(RUNNING))
            )
        ).all()
        died = sum(1 for shown_as, _ in await _shown(session, running) if shown_as == "failed")
        proposed = (
            await session.execute(
                select(func.count())
                .select_from(PmoLink)
                .where(PmoLink.project_id == project_id, PmoLink.status == "proposed")
            )
        ).scalar_one()
        return ImportsSummaryView(
            last=last,
            last_day=last.created_at.astimezone(tz).date() if last else None,
            failed=stored_failed + died,
            links_proposed=proposed,
            by_source=by_source,
        )


@import_read_router.get("/pmo/imports/{import_id}")
async def get_import(
    import_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    store: Annotated[ObjectStore | None, Depends(get_object_store)] = None,
) -> ImportView:
    async with tenant_session(user.tenant_id) as session:
        row = (
            await session.execute(select(PmoImport).where(PmoImport.id == import_id))
        ).scalar_one_or_none()
        if row is None:
            raise PmoError(404, "import_not_found")
        files = (
            (
                await session.execute(
                    select(PmoImportFile)
                    .where(PmoImportFile.import_id == import_id)
                    .order_by(PmoImportFile.role.desc())
                )
            )
            .scalars()
            .all()
        )
        status, error_code = await shown_status(
            session, "pmo_import", row.id, row.status, row.error_code, RUNNING
        )
        if (
            store is not None
            and row.source_kind == "escrow"
            and row.status in RUNNING
            and status == "failed"
        ):
            # Its job died without ending it: fail it for good and drop the buyer-data file.
            await uploads.reconcile_interrupted(session, store, row.id)
            await session.refresh(row)
        report = row.report
        return ImportView(
            id=row.id,
            project_id=row.project_id,
            source_kind=row.source_kind,
            profile_key=row.profile_key,
            status=status,
            error_code=error_code,
            counts=report["counts"] if report else None,
            created_by=row.created_by,
            created_at=row.created_at,
            finished_at=row.finished_at,
            filenames=[f.filename for f in files],
            options=row.options,
            report=report,
            # The proposal quotes rows of the file (a cost import's amounts among them): only a
            # user who may confirm the mapping (CAN_UPLOAD, as ``confirm_mapping``) gets it.
            mapping_proposal=row.mapping_proposal if holds_any(user.roles, CAN_UPLOAD) else None,
            result_ref=row.result_ref,
            files=[FileView.model_validate(f) for f in files],
        )


class ProfileFieldView(BaseModel):
    name: str
    required: bool
    type: FieldType


class ProfileView(BaseModel):
    key: str
    system: str
    record: str
    status: str
    source_report: str
    # How a line is told apart (key, period, key_or_period, snapshot); the upload asks for a
    # period or an as-of date by it. None for profiles that are not ERP cost.
    line_identity_mode: IdentityMode | None
    fields: list[ProfileFieldView]


def _profile_view(profile: Profile) -> ProfileView:
    return ProfileView(
        key=profile.key,
        system=profile.system,
        record=profile.record,
        status=profile.status,
        source_report=profile.source_report,
        line_identity_mode=profile.line_identity.mode if profile.line_identity else None,
        fields=[
            ProfileFieldView(name=name, required=spec.required, type=profile.field_type(name))
            for name, spec in profile.mappable().items()
        ],
    )


@import_read_router.get("/pmo/profiles")
async def list_profiles(
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
) -> list[ProfileView]:
    """The built-in mapping profiles and the columns each one maps. The route lets ``pmo`` or
    ``offplan_escrow`` in; a company licensed for escrow alone gets the escrow profiles only,
    which its import screen and mapping editor need."""
    async with tenant_session(user.tenant_id) as session:
        ent = await licence_state.load_entitlements(session, user.tenant_id)
    pmo = "pmo" in ent.licensed
    return [_profile_view(p) for p in load_profiles().values() if pmo or p.system == "escrow"]


MAX_VALUE_MAP_ENTRIES = 2000


class MappingIn(BaseModel):
    """The confirmed mapping: canonical field -> file header (null: not in the file), and the
    tenant's value maps (field -> file value -> canonical value)."""

    model_config = ConfigDict(extra="forbid")

    mapping: dict[str, str | None]
    value_maps: dict[str, dict[str, str]] = Field(default_factory=dict)


class MappingConfirmed(BaseModel):
    import_id: uuid.UUID
    status: str


def _checked_mapping(
    profile: Profile, headers: list[str], body: MappingIn
) -> dict[str, str | None]:
    """The mapping with every header spelled as in the file; 422 when it cannot be used."""
    mappable = profile.mappable()
    unknown = sorted(set(body.mapping) - set(mappable))
    bad_maps = sorted(set(body.value_maps) - set(profile.value_maps))
    off_list = sorted(
        f"{name}={target}"
        for name, maps in body.value_maps.items()
        for target in set(maps.values())
        if target not in ENUM_VALUES.get(name, frozenset())
    )
    too_many = sum(len(m) for m in body.value_maps.values()) > MAX_VALUE_MAP_ENTRIES
    if unknown or bad_maps or off_list or too_many:
        names = ", ".join(unknown + bad_maps + off_list)
        raise PmoError(422, "invalid_mapping", f"{MESSAGES['invalid_mapping']} ({names})")
    actual: dict[str, str] = {}
    for header in headers:
        actual.setdefault(normalize_header(header), header)
    resolved: dict[str, str | None] = {}
    absent: list[str] = []
    for name in mappable:
        chosen = body.mapping.get(name)
        if chosen is None:
            resolved[name] = None
        elif normalize_header(chosen) in actual:
            resolved[name] = actual[normalize_header(chosen)]
        else:
            absent.append(chosen)
    missing = missing_required(profile, resolved)
    if missing or absent:
        detail = MESSAGES["missing_required"]
        if missing:
            detail += f" Map: {', '.join(missing)}."
        if absent:
            detail += f" Not in the file: {', '.join(absent)}."
        raise PmoError(422, "missing_required", detail)
    return resolved


@import_read_router.put("/pmo/imports/{import_id}/mapping")
async def confirm_mapping(
    import_id: uuid.UUID,
    body: MappingIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
) -> MappingConfirmed:
    """Confirm the column mapping of an import that stopped at ``needs_mapping``.

    The mapping is remembered for the tenant and the profile, the import goes back to
    ``queued`` and its job runs again.
    """
    async with tenant_session(user.tenant_id) as session:
        row = (
            await session.execute(
                select(PmoImport).where(PmoImport.id == import_id).with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            raise PmoError(404, "import_not_found")
        # The route lets an escrow-only licence in: it may confirm the mapping of its own imports.
        await _require_licence(
            session, user, "offplan_escrow" if row.source_kind == "escrow" else "pmo"
        )
        if row.status != "needs_mapping":
            raise PmoError(409, "import_not_awaiting_mapping")
        proposal = row.mapping_proposal or {}
        profile = get_profile(str(proposal.get("profile_key") or row.profile_key or ""))
        if profile is None:
            raise PmoError(422, "invalid_mapping")
        resolved = _checked_mapping(profile, list(proposal.get("headers") or []), body)
        stmt = pg_insert(PmoMapping).values(
            tenant_id=user.tenant_id,
            profile_key=profile.key,
            mapping=resolved,
            value_maps=body.value_maps,
            confirmed_by=user.user_id,
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[PmoMapping.tenant_id, PmoMapping.profile_key],
                set_={
                    "mapping": stmt.excluded.mapping,
                    "value_maps": stmt.excluded.value_maps,
                    "confirmed_by": stmt.excluded.confirmed_by,
                    "confirmed_at": func.now(),
                },
            )
        )
        await session.execute(
            update(PmoImport)
            .where(PmoImport.id == import_id)
            .values(
                status="queued",
                mapping_proposal=None,
                error_code=None,
                finished_at=None,
                report=None,
            )
        )
        await enqueue(session, user.tenant_id, "pmo_import", import_id)
        await record_event(
            session,
            user,
            action="pmo.mapping.confirmed",
            target_type="pmo_import",
            target_id=str(import_id),
            data={
                "profile_key": profile.key,
                "mapped": sorted(n for n, h in resolved.items() if h is not None),
            },
        )
    return MappingConfirmed(import_id=import_id, status="queued")


router.include_router(settings_router)
router.include_router(schedule_router)
router.include_router(mail_router)
router.include_router(unifier_router)
router.include_router(cost_router)
router.include_router(links_router)

# The upload, the two import reads and the mapping confirmation sit outside ``router``: their
# guard accepts ``pmo`` or ``offplan_escrow`` (``create_import`` limits an escrow-only licence to
# the P6 and escrow kinds).
upload_guarded_router = APIRouter(
    tags=["pmo"], dependencies=[Depends(any_module_guard("pmo", "offplan_escrow"))]
)
upload_guarded_router.include_router(upload_router)
upload_guarded_router.include_router(import_read_router)
