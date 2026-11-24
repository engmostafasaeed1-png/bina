"""Aconex mail: the register loader, the zip of PDFs, and the Aconex importer.

The register loads in one tenant transaction (Plan 04's rule for every importer). The zip is the
one exception, because a few thousand PDFs are too many for one transaction: its entries commit
in batches of ``ZIP_BATCH``. A batch is idempotent, so a retried job simply links what is still
missing: a PDF that was ingested already is a duplicate of its document and links that, and a
link that exists counts as ``attachments_already_linked``. Objects that a rolled back batch wrote
are deleted again. Whichever step comes last ends the import (``done``, report, in its own
transaction), so a crash after it cannot fail a good import; if a batch fails on the job's final
attempt the import ends ``failed`` with a report, as for every importer.

A mail's number is its identity, normalised (NFKC, upper case, trimmed). The same normalised form
is used for ``in_reply_to``, so replies find their mail whichever way the export spells it.

Thread roots are recomputed for the whole project after every load. A mail's root is its own
``thread_ref`` when it has one. Otherwise the chain of ``in_reply_to`` is followed up (at most
``MAX_THREAD_DEPTH`` hops, never through a mail twice) until a mail that has a ``thread_ref``
(its reference is the root), a mail that replies to nothing (its number), or a number that is not
in the register (that number: replies to the same missing mail share a thread). A cycle takes the
smallest number in it. A reply is thus in the thread of the mail it answers even when only that
mail names the thread.

The zip is read defensively. Names are never used as paths (nothing is extracted); a name with
``..``, a backslash, a leading ``/`` or a drive letter is skipped as unmatched. An entry is
skipped without being read when its declared size is over the 32 MB PDF limit or it deflates by
more than ``MAX_COMPRESSION_RATIO``; what is read is capped again at the limit, whatever the
header says. At most ``MAX_ENTRIES`` entries and ``MAX_TOTAL_BYTES`` bytes are read; past either
cap the rest are skipped. A zip inside the zip is never opened.
"""

import asyncio
import io
import json
import re
import unicodedata
import uuid
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final, Literal

from pypdf import PdfReader
from sqlalchemy import insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.intake import MAX_BYTES, IntakeError, discard_object, ingest_pdf
from app.pmo.models import MailAttachment, MailItem
from app.pmo.reasons import ReasonCode
from app.pmo.runner import (
    IMPORTERS,
    ImportAbandoned,
    ImportContext,
    ImportOutcome,
    ImportRefused,
)
from app.pmo.schedule import lock_pmo_project
from app.pmo.sources.mapping import (
    MappingProposal,
    SavedMapping,
    cell_text,
    map_row,
    merged_value_maps,
    resolve_mapping,
)
from app.pmo.sources.profiles import Profile, get_profile
from app.pmo.sources.tabular import CellValue, Row, normalize_header, open_tabular

DEFAULT_PROFILE: Final = "aconex_mail_register"
BATCH: Final = 2000  # register rows per query and per heartbeat
ZIP_BATCH: Final = 50  # zip entries per transaction
MAX_ENTRIES: int = 5_000
MAX_TOTAL_BYTES: int = 2 * 1024**3
MAX_PDF_BYTES: Final = MAX_BYTES  # Plan 01's limit for one PDF
MAX_COMPRESSION_RATIO: Final = 100  # a PDF barely deflates; more means a bomb
RATIO_FLOOR_BYTES: Final = 1024 * 1024  # smaller entries cannot hurt
MAX_THREAD_DEPTH: int = 1000
NAME_SEPARATORS: Final = "_- ."  # what may follow a mail number at the start of a file name

# The stored fields a changed register row can change; ``mail_number`` is the key.
_FIELDS: Final = (
    "mail_type_raw",
    "category",
    "direction",
    "subject",
    "from_user",
    "from_org",
    "to_users",
    "to_orgs",
    "cc",
    "sent_on",
    "sent_at",
    "response_required_by",
    "in_reply_to",
    "thread_ref",
    "status_raw",
)


def normalize_number(value: str) -> str:
    """A mail number as it is stored and compared: NFKC, upper case, trimmed."""
    return unicodedata.normalize("NFKC", value).upper().strip()


def _actor(tenant_id: uuid.UUID, user_id: str) -> CurrentUser:
    return CurrentUser(user_id=user_id, tenant_id=tenant_id, email="", roles=frozenset())


def _split(value: str | None) -> list[str]:
    """A recipient cell as a list: Aconex separates names with ``;`` (or a new line)."""
    return [part.strip() for part in re.split(r"[;\n]", value or "") if part.strip()]


def direction_of(from_org: str | None, to_orgs: list[str], own: str | None) -> str:
    """``outgoing`` when the mail is from ``own`` (the project's own organisation), ``incoming``
    when it is to it, else ``other``; names compare normalised (NFKC, case, spacing)."""
    if not own:
        return "other"
    wanted = normalize_header(own)
    if from_org and normalize_header(from_org) == wanted:
        return "outgoing"
    if any(normalize_header(o) == wanted for o in to_orgs):
        return "incoming"
    return "other"


def _timestamp(raw: CellValue, formats: list[str]) -> datetime | None:
    """The time of day of a sent date, when the cell has one (the mapped date drops it)."""
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None)
    if not isinstance(raw, str):
        return None
    for fmt in formats:
        if "%H" in fmt:
            try:
                return datetime.strptime(raw.strip(), fmt)
            except ValueError:
                continue
    return None


def _prepare(
    profile: Profile,
    saved: SavedMapping,
    maps: dict[str, dict[str, str]],
    raw: Mapping[str, CellValue],
    number: int,
    own: str | None,
    ictx: ImportContext,
) -> dict[str, Any] | None:
    """One register row as the stored fields, or ``None`` after the report counted the skip."""
    report = ictx.report
    values = map_row(profile, saved.mapping, maps, raw, report, number)
    if values is None:
        return None
    if values.get("sent_at") is None:  # the date a mail was sent is its place in the register
        report.skip(number, "missing_required", "sent_at")
        return None
    type_header = saved.mapping.get("mail_type")
    sent_header = saved.mapping.get("sent_at")
    to_orgs = _split(values.get("to_orgs"))
    from_org = values.get("from_org")
    replies_to = values.get("in_reply_to")
    return {
        "mail_number": normalize_number(values["mail_number"]),
        "mail_type_raw": (cell_text(raw.get(type_header)) or None) if type_header else None,
        "category": values.get("mail_type") or "other",
        "direction": direction_of(from_org, to_orgs, own),
        "subject": values.get("subject"),
        "from_user": values.get("from_user"),
        "from_org": from_org,
        "to_users": _split(values.get("to_users")),
        "to_orgs": to_orgs,
        "cc": _split(values.get("cc")),
        "sent_on": values["sent_at"],
        "sent_at": _timestamp(raw.get(sent_header), profile.date_formats) if sent_header else None,
        "response_required_by": values.get("response_required_by"),
        "in_reply_to": normalize_number(replies_to) if replies_to else None,
        "thread_ref": normalize_number(values["thread_ref"]) if values.get("thread_ref") else None,
        "status_raw": values.get("status"),
    }


async def _creator(session: AsyncSession, ictx: ImportContext) -> str:
    created_by: str = (
        await session.execute(
            text("select created_by from pmo_imports where id = :i"), {"i": ictx.import_id}
        )
    ).scalar_one()
    return created_by


async def _commit_point(session: AsyncSession, ictx: ImportContext, *, done: bool) -> None:
    """Run in every transaction that commits records: prove this run is still the job's current
    run (a stale run raises ``ImportAbandoned`` and rolls back) and store the running report with
    those records, so a failure later still reports what is in history. With ``done`` the import
    ends (``done``) in the same transaction."""
    await ictx.heartbeat(force=True)
    ending = ", status = 'done', finished_at = now()" if done else ""
    current = await session.execute(
        text(
            "update pmo_imports set report = cast(:r as jsonb)"
            + ending
            + " where id = :i and status = 'parsing'"
        ),
        {"i": ictx.import_id, "r": json.dumps(ictx.report.to_json())},
    )
    if not current.rowcount:  # type: ignore[attr-defined]
        raise ImportAbandoned(str(ictx.import_id))


# Roots of the mail whose thread is not simply its own: the walk starts at every mail with an
# ``in_reply_to`` and no ``thread_ref`` and ends where the module docstring says.
_THREAD_ROOTS = text(
    """
    with recursive walk as (
        select m.id as start_id, m.in_reply_to as hop, 1 as depth, array[m.mail_number] as seen
        from mail_items m
        where m.project_id = :p and m.thread_ref is null and m.in_reply_to is not null
        union all
        select w.start_id, p.in_reply_to, w.depth + 1, w.seen || p.mail_number
        from walk w
        join mail_items p on p.project_id = :p and p.mail_number = w.hop
        where p.thread_ref is null and p.in_reply_to is not null
          and not p.mail_number = any(w.seen) and w.depth < :depth
    ),
    last_step as (
        select distinct on (start_id) start_id, hop, seen from walk order by start_id, depth desc
    ),
    roots as (
        select s.start_id,
               case when s.hop = any(s.seen) then (select min(x) from unnest(s.seen) x)
                    else coalesce(p.thread_ref, s.hop) end as root
        from last_step s
        left join mail_items p on p.project_id = :p and p.mail_number = s.hop
    )
    update mail_items m set thread_root = r.root
    from roots r where m.id = r.start_id and m.thread_root is distinct from r.root
    """
)


async def recompute_threads(session: AsyncSession, project_id: uuid.UUID) -> None:
    """Set ``thread_root`` of every mail of the project (see the module docstring)."""
    await session.execute(
        text(
            "update mail_items set thread_root = coalesce(thread_ref, mail_number) "
            "where project_id = :p and (thread_ref is not null or in_reply_to is null) "
            "and thread_root is distinct from coalesce(thread_ref, mail_number)"
        ),
        {"p": project_id},
    )
    await session.execute(_THREAD_ROOTS, {"p": project_id, "depth": MAX_THREAD_DEPTH})


async def recompute_directions(
    session: AsyncSession, project_id: uuid.UUID, own_organisation: str | None
) -> int:
    """Set ``direction`` of every mail of the project for a new own organisation, in the
    caller's transaction. Returns how many mails changed."""
    found = await session.execute(
        select(MailItem.id, MailItem.from_org, MailItem.to_orgs, MailItem.direction).where(
            MailItem.project_id == project_id
        )
    )
    changes: list[dict[str, Any]] = []
    for mail_id, from_org, to_orgs, current in found:
        wanted = direction_of(from_org, to_orgs, own_organisation)
        if wanted != current:
            changes.append({"id": mail_id, "direction": wanted})
    for start in range(0, len(changes), BATCH):
        await session.execute(update(MailItem), changes[start : start + BATCH])
    return len(changes)


# --- the register ----------------------------------------------------------------------


async def _flush(
    session: AsyncSession, ictx: ImportContext, batch: dict[str, dict[str, Any]]
) -> None:
    """Insert the new mails of ``batch`` (keyed by number) and update the changed ones."""
    columns = [getattr(MailItem, f) for f in _FIELDS]
    found = await session.execute(
        select(
            MailItem.id,
            MailItem.mail_number,
            MailItem.first_import_id,
            MailItem.last_import_id,
            *columns,
        ).where(MailItem.project_id == ictx.project_id, MailItem.mail_number.in_(list(batch)))
    )
    existing = {row.mail_number: row for row in found}
    new: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    for number, fields in batch.items():
        row = existing.get(number)
        if row is None:
            new.append(
                {
                    **fields,
                    "id": uuid.uuid4(),
                    "tenant_id": ictx.tenant_id,
                    "project_id": ictx.project_id,
                    "thread_root": number,
                    "first_import_id": ictx.import_id,
                    "last_import_id": ictx.import_id,
                }
            )
            continue
        # A retry after a partial commit finds this import's own rows: they count as they did
        # the first time (created here: imported; last changed here: updated).
        differs = any(getattr(row, name) != fields[name] for name in _FIELDS)
        if differs:
            update_fields = {k: v for k, v in fields.items() if k != "mail_number"}
            changed.append(
                {"id": row.id, **update_fields, "last_import_id": ictx.import_id, "updated_at": now}
            )
        if row.first_import_id == ictx.import_id:
            ictx.report.imported()
        elif differs or row.last_import_id == ictx.import_id:
            ictx.report.updated()
        else:
            ictx.report.unchanged()
    if new:
        await session.execute(insert(MailItem), new)
        ictx.report.imported(len(new))
    if changed:
        await session.execute(update(MailItem), changed)


async def load_mail(
    session: AsyncSession,
    ictx: ImportContext,
    rows: Iterator[Row],
    profile: Profile,
    saved: SavedMapping,
    *,
    end_import: bool = True,
) -> None:
    """Load the register rows (``(row number, cells)`` as the tabular reader yields them) in
    the caller's transaction, then recompute the project's thread roots. A new number is
    imported, a known number with any changed field updated and one without unchanged; a repeat
    of a number inside the file is skipped as ``duplicate_in_file``. With ``end_import`` the
    import ends in this transaction (leave it off when a zip follows)."""
    report = ictx.report
    created_by = await _creator(session, ictx)
    await lock_pmo_project(session, ictx.tenant_id, ictx.project_id, created_by)
    own: str | None = (
        await session.execute(
            text("select own_organisation from pmo_projects where project_id = :p"),
            {"p": ictx.project_id},
        )
    ).scalar_one()
    if not own:
        report.warn("own_organisation_not_set")
    maps = merged_value_maps(profile, saved)

    seen: set[str] = set()
    batch: dict[str, dict[str, Any]] = {}
    for number, raw in rows:
        fields = _prepare(profile, saved, maps, raw, number, own, ictx)
        if fields is None:
            continue
        key = fields["mail_number"]
        if key in seen:
            report.skip(number, "duplicate_in_file", key)
            continue
        seen.add(key)
        batch[key] = fields
        if len(batch) >= BATCH:
            await _flush(session, ictx, batch)
            batch = {}
            await ictx.heartbeat()
    if batch:
        await _flush(session, ictx, batch)
    await recompute_threads(session, ictx.project_id)
    await _commit_point(session, ictx, done=end_import)


# --- the zip of PDFs -------------------------------------------------------------------


def read_limited(handle: IO[bytes], limit: int) -> bytes | None:
    """Read all of ``handle`` unless it holds more than ``limit`` bytes (then ``None``). Never
    holds more than ``limit + 1`` bytes, whatever size a zip header declared."""
    data = handle.read(limit + 1)
    return None if len(data) > limit else data


def _safe_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name:
        return False
    if re.match(r"[A-Za-z]:", name):
        return False
    return ".." not in name.split("/")


def match_mail(name: str, numbers: Mapping[str, uuid.UUID]) -> uuid.UUID | None:
    """The mail an entry belongs to: the one whose number is the entry's top folder, else the
    one whose number starts the file name, followed by ``_``, ``-``, a space or ``.`` (the
    longest such number wins)."""
    parts = name.split("/")
    if len(parts) > 1 and (found := numbers.get(normalize_number(parts[0]))) is not None:
        return found
    base = parts[-1]
    for end in range(len(base) - 1, 0, -1):
        if base[end] in NAME_SEPARATORS:
            found = numbers.get(normalize_number(base[:end]))
            if found is not None:
                return found
    return None


def _read_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes | None:
    with archive.open(info) as handle:
        return read_limited(handle, MAX_PDF_BYTES)


def _is_encrypted(data: bytes) -> bool:
    try:
        return bool(PdfReader(io.BytesIO(data)).is_encrypted)
    except Exception:  # an unreadable file is not_pdf, which ingest_pdf decides
        return False


@dataclass
class _ZipState:
    total: int = 0
    exhausted: bool = False
    created: list[str] = field(default_factory=list)  # storage keys written by this batch


async def _attach_entry(
    session: AsyncSession,
    ictx: ImportContext,
    user: CurrentUser,
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    index: int,
    mails: Mapping[str, uuid.UUID],
    state: _ZipState,
) -> None:
    report = ictx.report
    # Some Windows zippers write a backslash as the separator; names are never paths here, so
    # read it as one (traversal is still refused below).
    name = info.filename.replace("\\", "/")
    if index >= MAX_ENTRIES or state.exhausted:
        report.skip(None, "attachment_too_large", name)
        return
    if not _safe_name(name):
        report.skip(None, "attachment_unmatched", name)
        return
    base = name.rsplit("/", 1)[-1]
    if not base.lower().endswith(".pdf"):  # a nested zip is refused here as well
        report.skip(None, "not_pdf", name)
        return
    mail_id = match_mail(name, mails)
    if mail_id is None:
        report.skip(None, "attachment_unmatched", name)
        return
    if info.file_size > MAX_PDF_BYTES or (
        info.file_size > RATIO_FLOOR_BYTES
        and info.file_size > MAX_COMPRESSION_RATIO * max(info.compress_size, 1)
    ):
        report.skip(None, "attachment_too_large", name)
        return
    if state.total + info.file_size > MAX_TOTAL_BYTES:
        state.exhausted = True
        report.skip(None, "attachment_too_large", name)
        return
    if info.flag_bits & 0x1:  # a password protected zip entry
        report.skip(None, "attachment_encrypted", name)
        return
    try:
        data = await asyncio.to_thread(_read_entry, archive, info)
    except (RuntimeError, zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
        report.skip(None, "not_pdf", name)
        return
    if data is None:
        report.skip(None, "attachment_too_large", name)
        return
    state.total += max(len(data), info.file_size)
    if data.startswith(b"%PDF-") and await asyncio.to_thread(_is_encrypted, data):
        report.skip(None, "attachment_encrypted", name)
        return
    try:
        document = await ingest_pdf(session, ictx.store, user, base, "correspondence", data)
    except IntakeError as exc:
        if exc.code == "duplicate" and exc.existing_id is not None:
            document_id = exc.existing_id
        else:
            skips: dict[str, ReasonCode] = {
                "too_large": "attachment_too_large",
                "too_many_pages": "attachment_too_many_pages",
            }
            report.skip(None, skips.get(exc.code, "not_pdf"), name)
            return
    else:
        state.created.append(document.storage_key)
        document_id = document.id
    linked = await session.execute(
        pg_insert(MailAttachment)
        .values(
            tenant_id=ictx.tenant_id,
            mail_id=mail_id,
            document_id=document_id,
            filename=base,
            import_id=ictx.import_id,
        )
        .on_conflict_do_nothing()
        .returning(MailAttachment.mail_id)
    )
    report.extra("attachments_linked" if linked.first() else "attachments_already_linked")


async def attach_zip(
    ictx: ImportContext, zip_path: Path, user: CurrentUser, *, end_import: bool = True
) -> None:
    """Link the PDFs of the zip to the project's mail, ``ZIP_BATCH`` entries per transaction.

    Each PDF goes through ``ingest_pdf(kind="correspondence")`` as ``user`` (the import's
    creator); the skips, caps and checks are in the module docstring. With ``end_import`` the
    last transaction ends the import.
    """
    try:
        archive = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise ImportRefused("wrong_file_type") from None
    with archive:
        entries = [i for i in archive.infolist() if not i.is_dir()]
        async with tenant_session(ictx.tenant_id) as session:
            found = await session.execute(
                select(MailItem.mail_number, MailItem.id).where(
                    MailItem.project_id == ictx.project_id
                )
            )
            mails = {number: mail_id for number, mail_id in found}
        starts = list(range(0, len(entries), ZIP_BATCH)) or [0]
        state = _ZipState()
        for start in starts:
            state.created = []
            try:
                async with tenant_session(ictx.tenant_id) as session:
                    for offset, info in enumerate(entries[start : start + ZIP_BATCH]):
                        await _attach_entry(
                            session, ictx, user, archive, info, start + offset, mails, state
                        )
                        await ictx.heartbeat()
                    await _commit_point(session, ictx, done=start == starts[-1] and end_import)
            except BaseException:
                for key in state.created:  # the rows of this batch rolled back
                    await discard_object(ictx.store, key)
                raise


# --- the importer ----------------------------------------------------------------------


class AconexImporter:
    """The register first (when present), then the zip, which also matches mail that is already
    in Bina."""

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        profile = get_profile(ictx.profile_key or DEFAULT_PROFILE)
        if profile is None or profile.system != "aconex" or profile.record != "aconex_mail":
            raise ImportRefused("profile_wrong_system")
        register = ictx.files.get("primary")
        archive = ictx.files.get("attachments")
        if register is not None:
            kind: Literal["csv", "xlsx"] = "xlsx" if register.suffix.lower() == ".xlsx" else "csv"
            with open_tabular(
                register,
                kind,
                known_headers=profile.known_headers(),
                sheet_name=ictx.options.get("sheet_name") or None,
                encoding=str(ictx.options.get("encoding") or "auto").strip().lower(),
                report=ictx.report,
            ) as tab:
                for warning in tab.warnings:
                    ictx.report.warn(warning)
                async with tenant_session(ictx.tenant_id) as session:
                    resolved = await resolve_mapping(session, ictx, profile, tab)
                if isinstance(resolved, MappingProposal):
                    return ImportOutcome("needs_mapping", mapping_proposal=asdict(resolved))
                async with tenant_session(ictx.tenant_id) as session:
                    await load_mail(
                        session, ictx, tab.rows, profile, resolved, end_import=archive is None
                    )
        if archive is not None:
            async with tenant_session(ictx.tenant_id) as session:
                created_by = await _creator(session, ictx)
            await attach_zip(ictx, archive, _actor(ictx.tenant_id, created_by))
        return ImportOutcome("done")


IMPORTERS["aconex"] = AconexImporter()
