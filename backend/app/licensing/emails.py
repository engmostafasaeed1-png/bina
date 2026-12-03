"""The licence warning email: one message in English and Arabic, sent to a tenant's admins.

It holds only the fields of ``WarningFacts``: dates, day counts and a link to the Licence screen.
Never a customer name, a user name or anything from the tenant's documents. Every value is
HTML-escaped in the HTML part, and the subject is one line.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from typing import Literal, get_args

from app.notices.calendar import format_dual

Step = Literal["d30", "d14", "d7", "d0", "grace_start", "grace_end"]
STEPS: tuple[Step, ...] = get_args(Step)

NEW_DEADLINES_EN = "New deadlines are no longer tracked."
NEW_DEADLINES_AR = "لن يتم تتبّع المواعيد النهائية الجديدة."


@dataclass(frozen=True)
class WarningFacts:
    ends_on: date  # the last licensed day
    grace_days: int
    days_left: int  # until ``ends_on``; negative once it has passed
    public_app_url: str

    @property
    def grace_last_day(self) -> date:
        return self.ends_on + timedelta(days=self.grace_days)


def _days_en(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def _days_ar(n: int) -> str:
    if n == 1:
        return "يوم واحد"
    if n == 2:
        return "يومان"
    if 3 <= n % 100 <= 10:
        return f"{n} أيام"
    if n % 100 >= 11:
        return f"{n} يومًا"
    return f"{n} يوم"


def subject_for(step: Step, facts: WarningFacts) -> str:
    if step in ("d30", "d14", "d7"):
        return f"Project 3D AI licence ends in {_days_en(max(facts.days_left, 1))}"
    if step == "d0":
        return "Project 3D AI licence ends today"
    if step == "grace_start":
        return f"Project 3D AI licence has ended: {facts.grace_days}-day grace period started"
    return "Project 3D AI is now read-only: new deadlines are no longer tracked"


def _lines_en(step: Step, facts: WarningFacts) -> list[str]:
    ends = format_dual(facts.ends_on, "en")
    last = format_dual(facts.grace_last_day, "en")
    grace = f"{facts.grace_days}-day grace period"
    read_only = (
        "When the licence has ended and the grace period is over, Project 3D AI becomes read-only. "
        f"{NEW_DEADLINES_EN} Reminders for existing deadlines keep arriving, you can still mark "
        "notices as sent, and your data is kept."
    )
    if step in ("d30", "d14", "d7"):
        first = (
            f"Your Project 3D AI licence ends on {ends} ({_days_en(max(facts.days_left, 1))} left)."
        )
    elif step == "d0":
        first = f"Your Project 3D AI licence ends today, {ends}."
    elif step == "grace_start":
        first = (
            f"Your Project 3D AI licence ended on {ends}. "
            f"The {grace} has started and runs until {last}."
        )
    else:
        first = (
            f"Your Project 3D AI licence ended on {ends} "
            f"and the {grace} is over (it ended on {last})."
        )
    if step == "grace_end":
        return [
            first,
            f"Project 3D AI is now read-only. {NEW_DEADLINES_EN} Reminders for existing deadlines "
            "keep arriving, you can still mark notices as sent, and your data is kept.",
            "Upload a renewed licence on the Licence screen to restore full access.",
        ]
    if step == "grace_start":
        return [first, read_only, "Upload a renewed licence on the Licence screen."]
    ahead = f"After {ends} there is a {grace} (until {last}); everything keeps working."
    return [first, ahead, read_only, "Upload a renewed licence on the Licence screen."]


def _lines_ar(step: Step, facts: WarningFacts) -> list[str]:
    ends = format_dual(facts.ends_on, "ar")
    last = format_dual(facts.grace_last_day, "ar")
    grace = f"فترة سماح مدتها {_days_ar(facts.grace_days)}"
    kept = "تستمر تذكيرات المواعيد الحالية، ويمكنك تسجيل الإشعارات كمرسلة، وتبقى بياناتك محفوظة."
    read_only = (
        f"بعد انتهاء الترخيص وفترة السماح يصبح Project 3D AI للقراءة فقط. {NEW_DEADLINES_AR} {kept}"
    )
    if step in ("d30", "d14", "d7"):
        first = (
            f"ينتهي ترخيص Project 3D AI في {ends} (المتبقي {_days_ar(max(facts.days_left, 1))})."
        )
    elif step == "d0":
        first = f"ينتهي ترخيص Project 3D AI اليوم، {ends}."
    elif step == "grace_start":
        first = f"انتهى ترخيص Project 3D AI في {ends}. بدأت {grace} وتستمر حتى {last}."
    else:
        first = f"انتهى ترخيص Project 3D AI في {ends} وانتهت {grace} (في {last})."
    renew = "ارفع ترخيصًا مجددًا من شاشة الترخيص."
    if step == "grace_end":
        return [first, f"Project 3D AI الآن للقراءة فقط. {NEW_DEADLINES_AR} {kept}", renew]
    if step == "grace_start":
        return [first, read_only, renew]
    return [first, f"بعد {ends} تبدأ {grace} (حتى {last}) ويستمر كل شيء بالعمل.", read_only, renew]


def render_licence_warning(step: Step, facts: WarningFacts) -> tuple[str, str, str]:
    """The (subject, text, html) of one warning: the English part first, then the Arabic."""
    base = facts.public_app_url.rstrip("/")
    link_en = f"{base}/en/admin/licence"
    link_ar = f"{base}/ar/admin/licence"
    subject = subject_for(step, facts)
    english = _lines_en(step, facts)
    arabic = _lines_ar(step, facts)

    text = "\n".join(
        [
            subject,
            "",
            *english,
            f"Open the Licence screen: {link_en}",
            "",
            "---",
            "",
            *arabic,
            f"افتح شاشة الترخيص: {link_ar}",
            "",
        ]
    )

    def section(lines: list[str], link: str, label: str, lang: str, direction: str) -> str:
        paragraphs = "".join(f"<p>{escape(line)}</p>" for line in lines)
        anchor = f'<p><a href="{escape(link, quote=True)}">{escape(label)}</a></p>'
        return f'<div lang="{lang}" dir="{direction}">{paragraphs}{anchor}</div>'

    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(subject)}</title></head>"
        '<body style="font-family:sans-serif">'
        f"{section(english, link_en, 'Open the Licence screen', 'en', 'ltr')}"
        "<hr>"
        f"{section(arabic, link_ar, 'افتح شاشة الترخيص', 'ar', 'rtl')}"
        "</body></html>"
    )
    return subject, text, html
