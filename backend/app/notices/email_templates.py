"""Reminder emails in English and Arabic.

An email carries only these fields: the duty title, its clause reference, the due date in both
calendars, the days left, the owner's name and a link to the deadline in Bina. Never contract
text, letter text, citations or an event's description: ``ReminderContext`` has no field for
them. Every value is HTML-escaped in the HTML part, and the subject is one line.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from html import escape
from typing import Literal

from app.notices.calendar import format_dual

Lang = Literal["en", "ar"]
Step = Literal["d14", "d7", "d3", "d1", "overdue", "new_deadline"]

# Characters that break a header line (CR, LF and the other Unicode line breaks).
_LINE_BREAKS = dict.fromkeys(map(ord, "\r\n\v\f\x1c\x1d\x1e\x85  "), " ")


@dataclass(frozen=True)
class ReminderContext:
    clock_id: uuid.UUID
    step: Step
    title: str
    clause_ref: str
    due_date: date
    days_left: int  # negative once overdue
    owner_name: str
    public_app_url: str
    immediate: bool = False  # the duty is due at once: no days are counted


def link(ctx: ReminderContext, lang: Lang) -> str:
    return f"{ctx.public_app_url.rstrip('/')}/{lang}/notices/{ctx.clock_id}"


def one_line(value: str) -> str:
    return " ".join(value.translate(_LINE_BREAKS).split())


def _days_en(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def days_phrase_en(days_left: int) -> str:
    if days_left > 0:
        return f"{_days_en(days_left)} left"
    if days_left == 0:
        return "due today"
    return f"overdue by {_days_en(-days_left)}"


def _days_ar(n: int, *, oblique: bool) -> str:
    """``n`` days in Arabic, with the noun agreeing with the number."""
    if n == 1:
        return "يوم واحد"
    if n == 2:
        return "يومين" if oblique else "يومان"
    tail = n % 100
    if 3 <= tail <= 10:
        return f"{n} أيام"
    if 11 <= tail <= 99:
        return f"{n} يومًا"
    return f"{n} يوم"


def days_phrase_ar(days_left: int) -> str:
    if days_left > 0:
        return f"المتبقي {_days_ar(days_left, oblique=False)}"
    if days_left == 0:
        return "مستحق اليوم"
    return f"متأخر منذ {_days_ar(-days_left, oblique=True)}"


IMMEDIATE_EN = "due immediately"
IMMEDIATE_AR = "مستحق فوراً"
_KIND_EN = {"overdue": "Overdue", "new_deadline": "New deadline"}
_KIND_AR = {"overdue": "متأخر", "new_deadline": "موعد نهائي جديد"}


def render_reminder(clock_summary: ReminderContext, lang: Lang) -> tuple[str, str, str]:
    """The (subject, text, html) of one reminder in ``lang``."""
    ctx = clock_summary
    url = link(ctx, lang)
    duty = one_line(f"{ctx.clause_ref} {ctx.title}")
    if lang == "ar":
        kind = _KIND_AR.get(ctx.step, "تذكير")
        days = IMMEDIATE_AR if ctx.immediate else days_phrase_ar(ctx.days_left)
        rows = [
            ("الإشعار", duty),
            ("تاريخ الاستحقاق", format_dual(ctx.due_date, "ar")),
            ("المدة", days),
            ("المسؤول", one_line(ctx.owner_name)),
        ]
        open_label = "افتح الموعد في Project 3D AI"
        footer = (
            "لا يحتوي هذا التذكير على نص العقد أو الخطابات. "
            "Project 3D AI لا يرسل الإشعارات نيابة عنك."
        )
        direction = "rtl"
    else:
        kind = _KIND_EN.get(ctx.step, "Reminder")
        days = IMMEDIATE_EN if ctx.immediate else days_phrase_en(ctx.days_left)
        rows = [
            ("Notice", duty),
            ("Due", format_dual(ctx.due_date, "en")),
            ("Time", days),
            ("Owner", one_line(ctx.owner_name)),
        ]
        open_label = "Open the deadline in Project 3D AI"
        footer = (
            "This reminder holds no contract or letter text. "
            "Project 3D AI never sends a notice for you."
        )
        direction = "ltr"

    subject = one_line(f"{kind}: {duty} – {days}")
    text = "\n".join(
        [kind, "", *(f"{label}: {value}" for label, value in rows), "", f"{open_label}: {url}"]
        + ["", footer, ""]
    )
    cells = "".join(
        f'<tr><th style="text-align:start;padding:4px 12px 4px 0">{escape(label)}</th>'
        f'<td style="padding:4px 0">{escape(value)}</td></tr>'
        for label, value in rows
    )
    html = (
        f'<!doctype html><html lang="{lang}" dir="{direction}"><head><meta charset="utf-8">'
        f"<title>{escape(subject)}</title></head>"
        f'<body dir="{direction}" style="font-family:sans-serif">'
        f'<h1 style="font-size:18px">{escape(kind)}</h1>'
        f"<table>{cells}</table>"
        f'<p><a href="{escape(url, quote=True)}">{escape(open_label)}</a></p>'
        f'<p style="color:#555;font-size:12px">{escape(footer)}</p>'
        "</body></html>"
    )
    return subject, text, html
