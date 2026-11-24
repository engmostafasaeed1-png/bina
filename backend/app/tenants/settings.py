"""Per-tenant work-calendar settings (time zone, weekend, holidays) and the letterhead template.

Every deadline calculation takes its calendar from ``get_work_settings``. A tenant without a
settings row has the defaults: Asia/Riyadh and a Friday-Saturday weekend, no holidays.

Weekend days are stored and shown as 0-6 with 0 = Sunday (so 5, 6 = Friday, Saturday). They
become ISO weekday numbers (Sunday = 7) for ``WorkCalendar``.

A change applies to calculations made afterwards only: a clock stores its own due date and
calculation when computed, and nothing here recomputes it. Every change is audited.
"""

import html
import io
import re
import uuid
import zipfile
from datetime import date
from functools import lru_cache
from typing import Any, Literal
from xml.etree import ElementTree
from zoneinfo import ZoneInfo, available_timezones

from sqlalchemy import ARRAY, Date, Integer, Text, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.audit import record_event
from app.auth import CurrentUser
from app.documents.models import Base
from app.documents.storage import ObjectStore
from app.notices.calendar import WorkCalendar

DEFAULT_TIME_ZONE = "Asia/Riyadh"
DEFAULT_WEEKEND: tuple[int, ...] = (5, 6)  # Friday, Saturday (0 = Sunday)
HOLIDAY_NAME_MAX = 200

LETTERHEAD_MAX_BYTES = 5 * 1024 * 1024
LETTERHEAD_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
# Zip-bomb guards: the parts may unpack to at most this much, in at most this many entries.
LETTERHEAD_MAX_UNPACKED_BYTES = 50 * 1024 * 1024
LETTERHEAD_MAX_ENTRIES = 1000
_CONTENT_TYPES_PART = "[Content_Types].xml"
_MAIN_PART = "word/document.xml"
_CONTENT_TYPES_MAX_BYTES = 1024 * 1024
# Active or outside content that would be copied into every draft letter: ActiveX controls,
# embedded (OLE) objects, and relationships to outside targets (ruling R28: only web and email
# hyperlinks are allowed; an outside template link is removed instead, see check_letterhead).
_UNSAFE_FOLDERS = ("activex", "embeddings")
_UNSAFE_CONTENT_TYPES = (b"activex", b"oleobject")
_RELS_SUFFIX = ".rels"
_RELS_MAX_BYTES = 1024 * 1024

SettingsCode = Literal[
    "invalid_timezone",
    "invalid_weekend",
    "invalid_holiday",
    "not_found",
    "too_large",
    "not_docx",
    "macro_not_allowed",
    "docx_too_large",
    "unsafe_content",
]

MESSAGES: dict[SettingsCode, str] = {
    "invalid_timezone": "Choose a time zone from the list, such as Asia/Riyadh.",
    "invalid_weekend": (
        "Weekend days are numbers 0-6 (0 is Sunday), each listed once, "
        "and at least one day of the week must be a working day."
    ),
    "invalid_holiday": f"Give the holiday a name of at most {HOLIDAY_NAME_MAX} characters.",
    "not_found": "Not found.",
    "too_large": "This file is over 5 MB. Upload a smaller letterhead.",
    "not_docx": "This file isn't a Word document. Upload a .docx file.",
    "macro_not_allowed": "This Word file contains macros. Save it as a plain .docx and upload it.",
    "docx_too_large": "This Word file unpacks to too much content. Upload a simpler letterhead.",
    "unsafe_content": (
        "This Word file contains controls, embedded objects or links to outside files. "
        "Remove them, save it as a plain .docx and upload it."
    ),
}
_STATUS: dict[SettingsCode, int] = {"not_found": 404, "too_large": 413}


class SettingsError(Exception):
    """A refused settings change: an HTTP status, a short code and a message for the user."""

    def __init__(self, code: SettingsCode) -> None:
        super().__init__(code)
        self.code = code
        self.message = MESSAGES[code]
        self.status_code = _STATUS.get(code, 422)


class TenantSettings(Base):
    """A tenant's settings row (absent = defaults). Tenant-scoped by RLS (migration 0011)."""

    __tablename__ = "tenant_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    timezone: Mapped[str] = mapped_column(Text)
    weekend: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    letterhead_key: Mapped[str | None] = mapped_column(Text)


class TenantHoliday(Base):
    """A non-working day of a tenant. Tenant-scoped by RLS (migration 0011)."""

    __tablename__ = "tenant_holidays"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    name: Mapped[str] = mapped_column(Text)


# --- Validation ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    return frozenset(available_timezones())


def valid_timezone(value: Any) -> str:
    """An IANA zone name from the tz database, else ``invalid_timezone``."""
    if not isinstance(value, str) or value.strip() not in _zones():
        raise SettingsError("invalid_timezone")
    return value.strip()


def valid_weekend(value: Any) -> list[int]:
    """Unique whole numbers 0-6 (0 = Sunday) leaving a working day, sorted."""
    if not isinstance(value, list) or not all(
        isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in value
    ):
        raise SettingsError("invalid_weekend")
    if len(set(value)) != len(value) or len(value) >= 7:
        raise SettingsError("invalid_weekend")
    return sorted(value)


def valid_holiday_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > HOLIDAY_NAME_MAX:
        raise SettingsError("invalid_holiday")
    return name


def iso_weekday(day: int) -> int:
    """0-6 with 0 = Sunday to ISO 1-7 with 7 = Sunday."""
    return 7 if day == 0 else day


# --- Reading ------------------------------------------------------------------------------


async def _row(session: AsyncSession, tenant_id: uuid.UUID) -> TenantSettings | None:
    return (
        await session.execute(select(TenantSettings).where(TenantSettings.tenant_id == tenant_id))
    ).scalar_one_or_none()


async def holidays(session: AsyncSession, tenant_id: uuid.UUID) -> list[TenantHoliday]:
    rows = await session.execute(
        select(TenantHoliday)
        .where(TenantHoliday.tenant_id == tenant_id)
        .order_by(TenantHoliday.day)
    )
    return list(rows.scalars())


async def current(session: AsyncSession, tenant_id: uuid.UUID) -> tuple[str, list[int], str | None]:
    """(time zone, weekend 0-6, letterhead key) of the tenant, defaults when there is no row."""
    row = await _row(session, tenant_id)
    if row is None:
        return DEFAULT_TIME_ZONE, list(DEFAULT_WEEKEND), None
    return row.timezone, sorted(row.weekend), row.letterhead_key


async def get_work_settings(
    session: AsyncSession, tenant_id: uuid.UUID
) -> tuple[ZoneInfo, WorkCalendar]:
    """The tenant's time zone and work calendar (defaults when it has no settings row).

    ``session`` is a ``tenant_session``; row-level security shows only its tenant's rows.
    """
    zone, weekend, _ = await current(session, tenant_id)
    days = frozenset(h.day for h in await holidays(session, tenant_id))
    return ZoneInfo(zone), WorkCalendar(
        weekend=frozenset(iso_weekday(d) for d in weekend), holidays=days
    )


# --- Changes ------------------------------------------------------------------------------


async def _upsert(session: AsyncSession, tenant_id: uuid.UUID, **values: Any) -> None:
    statement = insert(TenantSettings).values(tenant_id=tenant_id, **values)
    await session.execute(
        statement.on_conflict_do_update(index_elements=["tenant_id"], set_=values)
    )


async def update_settings(
    session: AsyncSession, user: CurrentUser, timezone: Any, weekend: Any
) -> tuple[str, list[int]]:
    """Validate and store the time zone and weekend; returns them as stored."""
    zone = valid_timezone(timezone)
    days = valid_weekend(weekend)
    # Lock the row (if any) so two concurrent changes audit the right "old" values.
    locked = (
        await session.execute(
            select(TenantSettings)
            .where(TenantSettings.tenant_id == user.tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    old_zone, old_days = (
        (locked.timezone, sorted(locked.weekend))
        if locked is not None
        else (DEFAULT_TIME_ZONE, list(DEFAULT_WEEKEND))
    )
    await _upsert(session, user.tenant_id, timezone=zone, weekend=days)
    await record_event(
        session,
        user,
        "settings.updated",
        "tenant_settings",
        str(user.tenant_id),
        data={
            "old": {"timezone": old_zone, "weekend": old_days},
            "new": {"timezone": zone, "weekend": days},
        },
    )
    return zone, days


async def get_holiday(session: AsyncSession, tenant_id: uuid.UUID, day: date) -> TenantHoliday:
    holiday = (
        await session.execute(
            select(TenantHoliday).where(
                TenantHoliday.tenant_id == tenant_id, TenantHoliday.day == day
            )
        )
    ).scalar_one_or_none()
    if holiday is None:
        raise SettingsError("not_found")
    return holiday


async def put_holiday(session: AsyncSession, user: CurrentUser, day: date, name: Any) -> str:
    """Add the holiday, or rename it; returns the stored (trimmed) name."""
    cleaned = valid_holiday_name(name)
    old = (
        await session.execute(
            select(TenantHoliday.name)
            .where(TenantHoliday.tenant_id == user.tenant_id, TenantHoliday.day == day)
            .with_for_update()
        )
    ).scalar_one_or_none()
    statement = insert(TenantHoliday).values(tenant_id=user.tenant_id, day=day, name=cleaned)
    await session.execute(
        statement.on_conflict_do_update(index_elements=["tenant_id", "day"], set_={"name": cleaned})
    )
    await record_event(
        session,
        user,
        "settings.holiday_set",
        "tenant_holiday",
        day.isoformat(),
        data={"name": cleaned, "old_name": old},
    )
    return cleaned


async def delete_holiday(session: AsyncSession, user: CurrentUser, day: date) -> None:
    removed = (
        await session.execute(
            delete(TenantHoliday)
            .where(TenantHoliday.tenant_id == user.tenant_id, TenantHoliday.day == day)
            .returning(TenantHoliday.name)
        )
    ).scalar_one_or_none()
    if removed is None:
        raise SettingsError("not_found")
    await record_event(
        session,
        user,
        "settings.holiday_deleted",
        "tenant_holiday",
        day.isoformat(),
        data={"name": removed},
    )


# --- Letterhead ---------------------------------------------------------------------------


def letterhead_key(tenant_id: uuid.UUID) -> str:
    return f"tenants/{tenant_id}/letterhead.docx"


def check_letterhead(data: bytes) -> bytes:
    """Check a letterhead and return the bytes to store.

    Refuse anything but a plain, macro-free ``.docx`` of bounded unpacked size, with no ActiveX
    controls, embedded objects or relationships to outside targets (ruling R28). The only
    outside relationships allowed are hyperlinks to ``http``, ``https`` or ``mailto`` targets,
    which Word follows only when clicked. An outside ``attachedTemplate`` link (common in
    letterheads made from a corporate ``.dotx``) is removed rather than refused: the returned
    file then has that relationship and its ``w:attachedTemplate`` element taken out, and is
    otherwise unchanged. Any other file is returned as given.

    Only the zip directory, ``[Content_Types].xml`` and the ``.rels`` parts (each bounded) are
    read, plus the part a removed template link belongs to; the whole file is unpacked only to
    write it back after such a removal; the rewritten file is then checked again in full, and
    refused if any outside link but an allowed hyperlink, or any reference to a removed link,
    is left. The content is never logged.
    """
    templates, settings_part = _inspect_letterhead(data)
    if not templates and settings_part is None:
        return data
    cleaned = _strip_templates(data, templates, settings_part)
    again, template_left = _inspect_letterhead(cleaned)
    if again or template_left is not None or _dangling_templates(cleaned, templates):
        raise SettingsError("unsafe_content")
    return cleaned


_SETTINGS_PART = "word/settings.xml"
_SETTINGS_RELS_PART = "word/_rels/settings.xml.rels"


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _inspect_letterhead(data: bytes) -> tuple[dict[str, set[str]], str | None]:
    """Every check of ``check_letterhead``. Returns the links to remove, by relationships part
    name (empty when there are none), and the name of ``word/settings.xml`` when it has any
    ``w:attachedTemplate`` element (``None`` otherwise).

    Every ``attachedTemplate`` element is removed whatever it points at (even a link typed as
    a hyperlink), and so is the relationship it uses when nothing else in the settings part
    refers to that id."""
    if len(data) > LETTERHEAD_MAX_BYTES:
        raise SettingsError("too_large")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > LETTERHEAD_MAX_ENTRIES:
                raise SettingsError("docx_too_large")
            # A part never unpacks past its declared size (zipfile stops there), so the sum of
            # declared sizes bounds what any later reader of this file can be made to unpack.
            if sum(e.file_size for e in entries) > LETTERHEAD_MAX_UNPACKED_BYTES:
                raise SettingsError("docx_too_large")
            names = {e.filename for e in entries}
            # Part names are case-insensitive (OPC): two entries that differ only in case (or
            # repeat a name) could be read differently by different readers.
            if len({n.lower() for n in names}) != len(entries):
                raise SettingsError("unsafe_content")
            if _CONTENT_TYPES_PART not in names or _MAIN_PART not in names:
                raise SettingsError("not_docx")
            if any(n.rsplit("/", 1)[-1].lower() == "vbaproject.bin" for n in names):
                raise SettingsError("macro_not_allowed")
            with archive.open(_CONTENT_TYPES_PART) as part:
                content_types = part.read(_CONTENT_TYPES_MAX_BYTES + 1)
            rels: dict[str, bytes] = {}
            for name in sorted(n for n in names if n.lower().endswith(_RELS_SUFFIX)):
                with archive.open(name) as part:
                    rels[name] = part.read(_RELS_MAX_BYTES + 1)
            by_lower = {n.lower(): n for n in names}
            settings_name = by_lower.get(_SETTINGS_PART)
            settings: bytes | None = None
            if settings_name is not None:
                with archive.open(settings_name) as part:
                    settings = part.read(_RELS_MAX_BYTES + 1)
    except _ZIP_ERRORS:
        raise SettingsError("not_docx") from None
    if len(content_types) > _CONTENT_TYPES_MAX_BYTES:
        raise SettingsError("docx_too_large")
    if _utf8_text(content_types) is None:  # a UTF-16 part would hide the checks below
        raise SettingsError("unsafe_content")
    lowered = content_types.lower()
    if b"macroenabled" in lowered or b"vbaproject" in lowered:
        raise SettingsError("macro_not_allowed")
    folders = {segment for n in names for segment in n.lower().split("/")[:-1]}
    if folders.intersection(_UNSAFE_FOLDERS) or any(t in lowered for t in _UNSAFE_CONTENT_TYPES):
        raise SettingsError("unsafe_content")
    # A relationships part has no relationships of its own; one for it is never genuine.
    if any((_source_part(n) or "").lower().endswith(_RELS_SUFFIX) for n in rels):
        raise SettingsError("unsafe_content")
    links = {name: ids for name, part in rels.items() if (ids := _template_links(part))}
    if settings is None or settings_name is None:
        return links, None
    template_ids: set[str] = set()
    other_ids: set[str] = set()
    found = False
    for element in _parse(settings).iter():
        values = {v.strip() for k, v in element.attrib.items() if _local(k) == "id"}
        if _local(element.tag) == "attachedTemplate":
            found = True
            template_ids |= values
        else:
            other_ids |= values
    settings_rels = by_lower.get(_SETTINGS_RELS_PART)
    unused = template_ids - other_ids
    if settings_rels is not None and unused:
        links[settings_rels] = links.get(settings_rels, set()) | unused
    return links, settings_name if found else None


# RuntimeError: an encrypted part; NotImplementedError: an unsupported compression method.
_ZIP_ERRORS = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    OSError,
    EOFError,
    ValueError,
    RuntimeError,
    NotImplementedError,
)
_HYPERLINK_TYPES = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        "http://purl.oclc.org/ooxml/officeDocument/relationships/hyperlink",
    }
)
_TEMPLATE_TYPES = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate",
        "http://purl.oclc.org/ooxml/officeDocument/relationships/attachedTemplate",
    }
)
_LINK_SCHEMES = frozenset({"http", "https", "mailto"})
_SCHEME_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*):")
_XML_DECL_ENCODING_RE = re.compile(r"""<\?xml[^>]*?\bencoding\s*=\s*["']([^"']*)["']""")
_RELATIONSHIP_RE = re.compile(r"<Relationship\b[^>]*?(?:/>|>.*?</Relationship\s*>)", re.S)
_TEMPLATE_ELEMENT_RE = re.compile(
    r"<(?P<p>[\w.\-]+:)?attachedTemplate\b(?P<attrs>[^>]*?)"
    r"(?:/>|>.*?</(?P=p)attachedTemplate\s*>)",
    re.S,
)
_ID_ATTRIBUTE_RE = re.compile(r"""\b[\w.\-]+:id\s*=\s*(["'])(.*?)\1""", re.S)


def _utf8_text(part: bytes) -> str | None:
    """The part as text when it is UTF-8 XML: it decodes as UTF-8, starts (after an optional
    byte-order mark and white space) with ``<``, declares no other encoding and no DTD.
    ``None`` otherwise, and for a part over the size bound."""
    if len(part) > _RELS_MAX_BYTES:
        return None
    try:
        text = part.decode("utf-8")
    except UnicodeDecodeError:
        return None
    start = text.removeprefix("﻿").lstrip(" \t\r\n")
    if not start.startswith("<"):
        return None
    declared = _XML_DECL_ENCODING_RE.match(start)
    if declared is not None and declared.group(1).strip().lower() not in ("utf-8", "utf8"):
        return None
    if "<!doctype" in text.lower():
        return None
    return text


def _parse(part: bytes) -> ElementTree.Element:
    """The parsed part; ``unsafe_content`` when it is not UTF-8 XML without a DTD."""
    text = _utf8_text(part)
    if text is None:
        raise SettingsError("unsafe_content")
    try:
        # Parsed from text, so expat reads it as UTF-8 whatever the declaration says.
        return ElementTree.fromstring(text.removeprefix("﻿"))
    except ElementTree.ParseError:
        raise SettingsError("unsafe_content") from None


def _safe_link(target: str) -> bool:
    """Whether a hyperlink target is a web or email address (not a file, UNC path or script)."""
    if target.startswith(("\\", "/")):
        return False
    scheme = _SCHEME_RE.match(target)
    return scheme is not None and scheme.group(1).lower() in _LINK_SCHEMES


def _template_links(rels: bytes) -> set[str]:
    """The ids of a relationships part's outside ``attachedTemplate`` links (to be removed).

    Refuses (``unsafe_content``) a part that is not UTF-8 XML, declares a DTD or does not
    parse, and any other outside relationship but a hyperlink to a web or email address. The
    part is parsed, so attributes written with character references still count.
    """
    found: set[str] = set()
    for element in _parse(rels).iter():
        if (element.get("TargetMode") or "").strip().lower() != "external":
            continue
        rel_type = (element.get("Type") or "").strip()
        rel_id = (element.get("Id") or "").strip()
        if rel_type in _HYPERLINK_TYPES and _safe_link((element.get("Target") or "").strip()):
            continue
        if rel_type in _TEMPLATE_TYPES and rel_id and element.tag.endswith("Relationship"):
            found.add(rel_id)
            continue
        raise SettingsError("unsafe_content")
    return found


def _source_part(rels_name: str) -> str | None:
    """The part a relationships part belongs to (``word/_rels/x.xml.rels`` -> ``word/x.xml``);
    ``None`` for the package's own ``_rels/.rels``."""
    folder, _, file_name = rels_name.rpartition("/")
    parent, _, rels_folder = folder.rpartition("/")
    source = file_name[: -len(_RELS_SUFFIX)]
    if rels_folder != "_rels" or not source:
        return None
    return f"{parent}/{source}" if parent else source


def _without_relationships(rels: bytes, ids: set[str]) -> bytes:
    """The relationships part with the relationships of these ids taken out, as written."""

    def keep(match: re.Match[str]) -> str:
        try:
            element = ElementTree.fromstring(match.group(0))
        except ElementTree.ParseError:
            return match.group(0)  # left in place, so the check after the removal refuses it
        return "" if (element.get("Id") or "").strip() in ids else match.group(0)

    text = _utf8_text(rels)
    if text is None:
        raise SettingsError("unsafe_content")
    return _RELATIONSHIP_RE.sub(keep, text).encode("utf-8")


def _without_template_elements(part: bytes, ids: set[str] | None) -> bytes:
    """The part with its ``attachedTemplate`` elements that point at these ids taken out (all
    of them when ``ids`` is ``None``)."""

    def keep(match: re.Match[str]) -> str:
        if ids is None:
            return ""
        found = _ID_ATTRIBUTE_RE.search(match.group("attrs"))
        removed = found is not None and html.unescape(found.group(2)).strip() in ids
        return "" if removed else match.group(0)

    text = _utf8_text(part)
    if text is None:
        raise SettingsError("unsafe_content")
    return _TEMPLATE_ELEMENT_RE.sub(keep, text).encode("utf-8")


def _dangling_templates(data: bytes, templates: dict[str, set[str]]) -> bool:
    """Whether a source part of the stripped file still has an ``attachedTemplate`` element
    pointing at a removed link (or no longer parses: ``_parse`` refuses it)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            by_lower = {n.lower(): n for n in archive.namelist()}
            for rels_name, ids in templates.items():
                source = by_lower.get((_source_part(rels_name) or "").lower())
                if source is None:
                    continue
                with archive.open(source) as part:
                    root = _parse(part.read(_RELS_MAX_BYTES + 1))
                if any(
                    element.tag.rsplit("}", 1)[-1] == "attachedTemplate"
                    and any(value.strip() in ids for value in element.attrib.values())
                    for element in root.iter()
                ):
                    return True
    except _ZIP_ERRORS:
        raise SettingsError("not_docx") from None
    return False


def _strip_templates(
    data: bytes, templates: dict[str, set[str]], settings_part: str | None = None
) -> bytes:
    """The letterhead with these outside template links removed (see ``check_letterhead``).

    Part names are matched ignoring case, and a part already changed is changed further from
    its changed bytes. Every ``attachedTemplate`` element of ``settings_part`` is removed. Every
    other part is copied as it is. ``check_letterhead`` checks the result again in full.
    """
    replaced: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:

            def current(name: str) -> bytes:
                if name in replaced:
                    return replaced[name]
                with archive.open(name) as part:
                    return part.read(_RELS_MAX_BYTES + 1)

            by_lower = {n.lower(): n for n in archive.namelist()}
            for rels_name, ids in templates.items():
                replaced[rels_name] = _without_relationships(current(rels_name), ids)
                source = by_lower.get((_source_part(rels_name) or "").lower())
                if source is not None:
                    replaced[source] = _without_template_elements(current(source), ids)
            if settings_part is not None:
                replaced[settings_part] = _without_template_elements(current(settings_part), None)
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as rewritten:
                for info in archive.infolist():
                    content = replaced.get(info.filename)
                    rewritten.writestr(info, archive.read(info) if content is None else content)
    except _ZIP_ERRORS:
        raise SettingsError("not_docx") from None
    return out.getvalue()


async def set_letterhead(
    session: AsyncSession, store: ObjectStore, user: CurrentUser, data: bytes
) -> int:
    """Check and store the letterhead (object storage, not ``documents``) and record its key;
    returns the stored size. The stored file is the checked one (``check_letterhead``).

    The row and audit are written first; the object is written last, so a failed upload rolls
    the transaction back.
    """
    stored = check_letterhead(data)
    key = letterhead_key(user.tenant_id)
    await _upsert(session, user.tenant_id, letterhead_key=key)
    await record_event(
        session,
        user,
        "settings.letterhead_set",
        "tenant_settings",
        str(user.tenant_id),
        data={"size_bytes": len(stored)},
    )
    await store.put(key, stored, LETTERHEAD_CONTENT_TYPE)
    return len(stored)


async def remove_letterhead(session: AsyncSession, user: CurrentUser) -> str:
    """Forget the letterhead; returns its object key for the caller to delete after commit."""
    row = (
        await session.execute(
            select(TenantSettings)
            .where(TenantSettings.tenant_id == user.tenant_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or row.letterhead_key is None:
        raise SettingsError("not_found")
    key = row.letterhead_key
    row.letterhead_key = None
    await session.flush()
    await record_event(
        session, user, "settings.letterhead_deleted", "tenant_settings", str(user.tenant_id)
    )
    return key
