"""The draw pack: a ZIP with the draw report in English and Arabic (``.docx``) and the files the
draw relies on (certificates and evidence, as they were uploaded).

The progress in the report is recomputed with the schedule update the draw froze, so a later
schedule import never changes it. The money annex (released so far, balances) is read live, as at
the draw's date, so a bank line or payment loaded or removed later changes it. No PDF engine and
no AI: the report text is the draw's own text or the template below.
"""

import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import IO, Final, Literal

from docx import Document
from sqlalchemy import case, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents.models import Document as StoredDocument
from app.documents.storage import ObjectStore
from app.escrow import draws
from app.escrow.errors import EscrowError
from app.escrow.models import (
    EscrowAccount,
    EscrowCertificate,
    EscrowDraw,
    EscrowDrawCertificate,
    EscrowDrawEvidence,
    EscrowFile,
    EscrowStage,
)
from app.escrow.money import has_money_data, money, released_by, released_total
from app.escrow.progress import NodeProgress, expected_progress
from app.escrow.warnings import RIYADH
from app.notices.calendar import format_dual
from app.notices.docx_render import _insert, _Writer, xml_safe
from app.projects.models import Project

Lang = Literal["en", "ar"]

# The report text used when the draw has none of its own (no AI needed): three sentences,
# joined by a space. The first and second change when there is no schedule update or no
# certificate linked to the draw.
SCHEDULE_EN: Final = (
    "Construction of {project} has reached {expected}% according to the schedule update of "
    "{data_date}."
)
SCHEDULE_AR: Final = (
    "بلغ التقدّم في إنشاء {project} نسبة {expected}% وفق تحديث الجدول الزمني بتاريخ {data_date}."
)
CERTIFIED_EN: Final = "The certified progress is {certified}% ({issued_by}, {issued_on})."
CERTIFIED_AR: Final = "التقدّم المعتمد هو {certified}% ({issued_by}، {issued_on})."
STAGE_EN: Final = "This request is for stage “{stage}”."
STAGE_AR: Final = "هذا الطلب للمرحلة «{stage}»."
TYPED_IN_EN: Final = (
    "Construction of {project} has reached {expected}% according to the figures entered."
)
TYPED_IN_AR: Final = "بلغ التقدّم في إنشاء {project} نسبة {expected}% وفق الأرقام المُدخلة."
NO_EXPECTED_EN: Final = "The expected progress of {project} is not available."
NO_EXPECTED_AR: Final = "التقدّم المتوقع لـ {project} غير متاح."

LABELS: Final[dict[Lang, dict[str, str]]] = {
    "en": {
        "title": "Escrow draw report",
        "project": "Project: ",
        "licence": "Escrow licence number: ",
        "stage": "Stage: ",
        "status": "Draw status: ",
        "created": "Prepared on: ",
        "submitted": "Submitted on: ",
        "expected": "Expected progress (schedule): ",
        "progress": "Progress by scope",
        "certificates": "Certificates",
        "evidence": "Evidence attached",
        "none": "None",
        "col_scope": "Scope",
        "col_name": "Name",
        "col_expected": "Expected %",
        "col_certified": "Certified %",
        "col_by": "Issued by",
        "col_date": "Date",
        "n_a": "not available",
        "scope_all": "Whole project",
        "money": "Amounts",
        "m_sold_value": "Sold value (SAR)",
        "m_collected": "Collected from buyers (SAR)",
        "m_released": "Released from the account (SAR)",
        "m_approved_unpaid": "Approved, not yet paid (SAR)",
        "m_expected_balance": "Expected balance (SAR)",
        "m_bank_balance": "Bank balance (SAR)",
        "draft": "draft",
        "submitted_s": "submitted",
        "approved": "approved",
        "rejected": "rejected",
        "paid": "paid",
    },
    "ar": {
        "title": "تقرير طلب صرف من حساب الضمان",
        "project": "المشروع: ",
        "licence": "رقم ترخيص حساب الضمان: ",
        "stage": "المرحلة: ",
        "status": "حالة الطلب: ",
        "created": "تاريخ الإعداد: ",
        "submitted": "تاريخ التقديم: ",
        "expected": "التقدّم المتوقع (الجدول الزمني): ",
        "progress": "التقدّم حسب النطاق",
        "certificates": "الشهادات",
        "evidence": "المرفقات",
        "none": "لا يوجد",
        "col_scope": "النطاق",
        "col_name": "الاسم",
        "col_expected": "المتوقع %",
        "col_certified": "المعتمد %",
        "col_by": "الجهة المُصدِرة",
        "col_date": "التاريخ",
        "n_a": "غير متاح",
        "scope_all": "المشروع كاملاً",
        "money": "المبالغ",
        "m_sold_value": "قيمة المبيعات (ريال)",
        "m_collected": "المحصَّل من المشترين (ريال)",
        "m_released": "المصروف من الحساب (ريال)",
        "m_approved_unpaid": "معتمد ولم يُصرف بعد (ريال)",
        "m_expected_balance": "الرصيد المتوقع (ريال)",
        "m_bank_balance": "رصيد البنك (ريال)",
        "draft": "مسودة",
        "submitted_s": "مُقدَّم",
        "approved": "معتمد",
        "rejected": "مرفوض",
        "paid": "مصروف",
    },
}

# Schema order: what must follow ``w:bidiVisual`` in a table's properties.
_TBLPR_AFTER_BIDI_VISUAL: Final = (
    "w:tblStyleRowBandSize",
    "w:tblStyleColBandSize",
    "w:tblW",
    "w:jc",
    "w:tblCellSpacing",
    "w:tblInd",
    "w:tblBorders",
    "w:shd",
    "w:tblLayout",
    "w:tblCellMar",
    "w:tblLook",
)
_STATUS_KEY: Final = {
    "draft": "draft",
    "submitted": "submitted_s",
    "approved": "approved",
    "rejected": "rejected",
    "paid": "paid",
}
# The files of one pack together; a bigger pack is refused (``pack_too_large``), ruling R26.
PACK_MAX_BYTES: Final = 200 * 1024 * 1024
_UNSAFE_NAME: Final = re.compile(r"[\x00-\x1f<>:\"|?*]")


@dataclass(frozen=True)
class CertificateRow:
    issued_on: date
    issued_by: str
    wbs_code: str | None
    certified_pct: Decimal


@dataclass(frozen=True)
class PackData:
    project_name: str
    project_code: str
    licence_number: str
    stage_name: str
    status: str
    created_on: date
    submitted_on: date | None
    data_date: date | None  # of the schedule update the draw froze; None without one
    expected_pct: Decimal | None  # the stage's frozen expected progress
    progress: list[NodeProgress]
    certificates: list[CertificateRow]
    evidence_names: list[str]
    certified: CertificateRow | None  # of the draw's own certificates, for the stage's scope
    report_text_en: str | None = None
    report_text_ar: str | None = None
    # The money annex (Task 11 fills it); None in step 1, so the report has no amounts section.
    money: list[tuple[str, str]] | None = field(default=None)


def _pct(value: Decimal | None, lang: Lang) -> str:
    return LABELS[lang]["n_a"] if value is None else format(value.normalize(), "f")


def template_text(data: PackData, lang: Lang) -> str:
    """The report text from the figures, in ``lang``."""
    en = lang == "en"
    values = {"project": data.project_name, "stage": data.stage_name}
    if data.expected_pct is None:
        first = (NO_EXPECTED_EN if en else NO_EXPECTED_AR).format(**values)
    elif data.data_date is None:
        first = (TYPED_IN_EN if en else TYPED_IN_AR).format(
            expected=_pct(data.expected_pct, lang), **values
        )
    else:
        first = (SCHEDULE_EN if en else SCHEDULE_AR).format(
            expected=_pct(data.expected_pct, lang),
            data_date=format_dual(data.data_date, lang),
            **values,
        )
    parts = [first]
    if data.certified is not None:
        parts.append(
            (CERTIFIED_EN if en else CERTIFIED_AR).format(
                certified=_pct(data.certified.certified_pct, lang),
                issued_by=data.certified.issued_by,
                issued_on=format_dual(data.certified.issued_on, lang),
            )
        )
    parts.append((STAGE_EN if en else STAGE_AR).format(**values))
    return " ".join(parts)


def render_report_docx(data: PackData, *, lang: Lang) -> bytes:
    """The draw report as ``.docx`` bytes; right to left for Arabic."""
    labels = LABELS[lang]
    doc = Document()
    writer = _Writer(doc, lang)
    writer.sections()

    def line(value: str, *, label: str = "", bold: bool = False) -> None:
        writer.line(xml_safe(value), label=label, bold=bold)

    def table(header: list[str], rows: list[list[str]]) -> None:
        grid = doc.add_table(rows=1 + len(rows), cols=len(header))
        grid.style = "Table Grid"
        if lang == "ar":
            _insert(grid._tbl.tblPr, "w:bidiVisual", _TBLPR_AFTER_BIDI_VISUAL)
        for r, values in enumerate([header, *rows]):
            for c, value in enumerate(values):
                paragraph = writer.style(grid.cell(r, c).paragraphs[0])
                writer.run(paragraph, xml_safe(value), bold=r == 0)

    line(labels["title"], bold=True)
    line(f"{data.project_name} ({data.project_code})", label=labels["project"])
    line(data.licence_number, label=labels["licence"])
    line(data.stage_name, label=labels["stage"])
    line(labels[_STATUS_KEY.get(data.status, "draft")], label=labels["status"])
    line(format_dual(data.created_on, lang), label=labels["created"])
    if data.submitted_on is not None:
        line(format_dual(data.submitted_on, lang), label=labels["submitted"])
    own = data.report_text_en if lang == "en" else data.report_text_ar
    line((own or "").strip() or template_text(data, lang))

    line(labels["expected"] + _pct(data.expected_pct, lang), bold=True)
    if data.data_date is not None:
        line(format_dual(data.data_date, lang))
    line(labels["progress"], bold=True)

    def scope_of(code: str | None) -> str:
        return labels["scope_all"] if code is None else code

    table(
        [labels["col_scope"], labels["col_name"], labels["col_expected"]],
        [
            [
                scope_of(n.wbs_code),
                n.name,
                labels["n_a"] if n.expected_pct is None else f"{_pct(n.expected_pct, lang)}%",
            ]
            for n in data.progress
        ],
    )

    line(labels["certificates"], bold=True)
    if data.certificates:
        table(
            [labels["col_scope"], labels["col_certified"], labels["col_by"], labels["col_date"]],
            [
                [
                    scope_of(c.wbs_code),
                    f"{_pct(c.certified_pct, lang)}%",
                    c.issued_by,
                    format_dual(c.issued_on, lang),
                ]
                for c in data.certificates
            ],
        )
    else:
        line(labels["none"])

    line(labels["evidence"], bold=True)
    for name in data.evidence_names:
        line(name)
    if not data.evidence_names:
        line(labels["none"])

    if data.money:
        line(labels["money"], bold=True)
        for key, value in data.money:
            line(value, label=f"{labels.get('m_' + key, key)}: ")

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def safe_name(name: str, fallback: str = "file") -> str:
    """A ZIP entry leaf from an uploaded name or a title: no folders, no ``..``, no characters
    Windows refuses; never empty."""
    leaf = re.split(r"[\\/]", name)[-1]
    leaf = _UNSAFE_NAME.sub("_", leaf).replace("..", "_").strip(" .")
    return leaf or fallback


def _numbered(name: str, taken: set[str]) -> str:
    """``name``, or ``name (2)``, ``name (3)`` before the extension, until it is free."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    candidate, n = name, 1
    while candidate.casefold() in taken:
        n += 1
        candidate = f"{stem} ({n}){ext}"
    taken.add(candidate.casefold())
    return candidate


async def draw_facts(session: AsyncSession, draw_id: uuid.UUID) -> PackData:
    """The pack's facts for a draw, with no file read: no evidence names. What the
    optional AI report is written from (404 as for the draw itself)."""
    return (await _assemble(session, draw_id)).data


@dataclass(frozen=True)
class _Assembled:
    data: PackData  # no evidence names yet
    project_code: str
    stage_position: int
    certificates: list[EscrowCertificate]
    draw_id: uuid.UUID


def _amount(value: Decimal) -> str:
    return f"{value:,.2f}"


async def approved_unpaid(
    session: AsyncSession, account_id: uuid.UUID, on: date, exclude: uuid.UUID
) -> Decimal:
    """What the account's other draws had been approved for by the end of ``on`` but had not
    released by then (``released_by``)."""
    cutoff = datetime.combine(on + timedelta(days=1), time.min, tzinfo=RIYADH)
    amount = case(
        (EscrowDraw.status == "paid", EscrowDraw.amount_paid), else_=EscrowDraw.requested_amount
    )
    total = (
        await session.execute(
            select(func.coalesce(func.sum(amount), 0)).where(
                EscrowDraw.account_id == account_id,
                EscrowDraw.id != exclude,
                EscrowDraw.status.in_(("approved", "paid")),
                EscrowDraw.approved_at.is_(None) | (EscrowDraw.approved_at < cutoff),
                (EscrowDraw.status == "approved") | not_(released_by(on)),
            )
        )
    ).scalar_one()
    return Decimal(total or 0)


async def _money_rows(
    session: AsyncSession, account: EscrowAccount, draw: EscrowDraw, on: date
) -> list[tuple[str, str]] | None:
    """The money annex as at the draw date; ``None`` when the account has no money data.
    Released is what paid draws had released by then, as the overview counts it (ruling R26);
    what was approved but not yet paid is its own row."""
    if not await has_money_data(session, account.id):
        return None
    view = await money(session, account, on)
    collected = draw.collected_to_date if draw.collected_to_date is not None else view.collected
    released = await released_total(session, account.id, on)
    rows = [
        ("sold_value", _amount(view.sold_value)),
        ("collected", _amount(collected)),
        ("released", _amount(released)),
        ("approved_unpaid", _amount(await approved_unpaid(session, account.id, on, draw.id))),
        ("expected_balance", _amount(collected - released)),
    ]
    if view.bank_balance is not None:
        rows.append(("bank_balance", _amount(view.bank_balance)))
    return rows


async def _assemble(session: AsyncSession, draw_id: uuid.UUID) -> _Assembled:
    draw, account = await draws.load_draw(session, draw_id)
    project = (
        await session.execute(select(Project).where(Project.id == account.project_id))
    ).scalar_one()
    stage = (
        await session.execute(select(EscrowStage).where(EscrowStage.id == draw.stage_id))
    ).scalar_one()
    # the update the draw froze (a typed-in figure has none: the draw's own number is shown)
    expected = await expected_progress(session, account, draw.schedule_update_id)

    cert_rows = list(
        (
            await session.execute(
                select(EscrowCertificate)
                .join(
                    EscrowDrawCertificate,
                    EscrowDrawCertificate.certificate_id == EscrowCertificate.id,
                )
                .where(EscrowDrawCertificate.draw_id == draw.id)
                .order_by(EscrowCertificate.issued_on, EscrowCertificate.created_at)
            )
        )
        .scalars()
        .all()
    )
    # the certificate the sentence cites: one of the draw's own (a later one never changes it)
    in_scope = [c for c in cert_rows if c.wbs_code == stage.wbs_code]
    chosen = in_scope or cert_rows
    certified = chosen[-1] if chosen else None

    def row(c: EscrowCertificate) -> CertificateRow:
        return CertificateRow(c.issued_on, c.issued_by, c.wbs_code, c.certified_pct)

    created_on = draw.created_at.astimezone(RIYADH).date()
    data = PackData(
        project_name=project.name,
        project_code=project.code,
        licence_number=account.licence_number,
        stage_name=stage.name,
        status=draw.status,
        created_on=created_on,
        submitted_on=None
        if draw.submitted_at is None
        else draw.submitted_at.astimezone(RIYADH).date(),
        data_date=expected.data_date,
        expected_pct=draw.expected_pct,
        progress=expected.nodes,
        certificates=[row(c) for c in cert_rows],
        evidence_names=[],
        certified=None if certified is None else row(certified),
        report_text_en=draw.report_text_en,
        report_text_ar=draw.report_text_ar,
        money=await _money_rows(session, account, draw, created_on),
    )
    return _Assembled(data, project.code, stage.position, cert_rows, draw.id)


async def build_pack(
    session: AsyncSession, store: ObjectStore, draw_id: uuid.UUID
) -> tuple[str, bytes]:
    """The pack's file name and its bytes, in memory (for tests and small packs)."""
    buffer = io.BytesIO()
    filename = await write_pack(session, store, draw_id, buffer)
    return filename, buffer.getvalue()


async def write_pack(
    session: AsyncSession, store: ObjectStore, draw_id: uuid.UUID, out: IO[bytes]
) -> str:
    """Write the pack's ZIP to ``out`` and return its file name
    (``escrow-draw-{project code}-{stage position}.zip``). The files are fetched one at a time and
    written straight into the ZIP, so at most one of them is held in memory.

    404 ``draw_not_found`` / ``escrow_not_available`` as for the draw itself; 422
    ``pack_too_large`` when its files total more than ``PACK_MAX_BYTES``; nothing is written then.
    """
    assembled = await _assemble(session, draw_id)
    cert_rows = assembled.certificates
    draw_id = assembled.draw_id

    sources: list[tuple[str, str, str, int]] = []  # (folder, name, storage key, size)
    seen_files: set[uuid.UUID] = set()
    for cert in cert_rows:
        if cert.file_id is not None and cert.file_id not in seen_files:
            seen_files.add(cert.file_id)
            file = await session.get(EscrowFile, cert.file_id)
            if file is not None:
                sources.append(("certificates", file.filename, file.storage_key, file.size_bytes))
    evidence_rows = (
        await session.execute(
            select(EscrowDrawEvidence.file_id, EscrowDrawEvidence.document_id)
            .where(EscrowDrawEvidence.draw_id == draw_id)
            .order_by(EscrowDrawEvidence.created_at, EscrowDrawEvidence.id)
        )
    ).all()
    for file_id, document_id in evidence_rows:
        if file_id is not None:
            file = await session.get(EscrowFile, file_id)
            if file is not None:
                sources.append(("evidence", file.filename, file.storage_key, file.size_bytes))
        elif document_id is not None:
            stored = await session.get(StoredDocument, document_id)
            if stored is not None:
                title = safe_name(stored.title, "document")
                if not title.lower().endswith(".pdf"):
                    title += ".pdf"
                sources.append(("evidence", title, stored.storage_key, stored.size_bytes))
    # refused before any file is read into memory
    if sum(size for *_, size in sources) > PACK_MAX_BYTES:
        raise EscrowError(422, "pack_too_large")

    taken: dict[str, set[str]] = {"certificates": set(), "evidence": set()}
    named = [
        (folder, _numbered(safe_name(name), taken[folder]), key) for folder, name, key, _ in sources
    ]

    data = replace(
        assembled.data,
        evidence_names=[name for folder, name, _ in named if folder == "evidence"],
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("report-en.docx", render_report_docx(data, lang="en"))
        zf.writestr("report-ar.docx", render_report_docx(data, lang="ar"))
        for folder, name, key in named:
            zf.writestr(f"{folder}/{name}", await store.get(key))
    code = safe_name(assembled.project_code, "project")
    return f"escrow-draw-{code}-{assembled.stage_position}.zip"
