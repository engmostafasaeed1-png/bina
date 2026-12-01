"""The licence warning email: subjects, both languages, dual dates, link, escaping."""

from dataclasses import replace
from datetime import date

import pytest

from app.licensing.emails import STEPS, Step, WarningFacts, render_licence_warning

FACTS = WarningFacts(
    ends_on=date(2026, 12, 31),
    grace_days=30,
    days_left=14,
    public_app_url="https://bina.example.com/",
)
AR_NO_NEW_DEADLINES = "لن يتم تتبّع المواعيد النهائية الجديدة."


def test_subjects_are_the_agreed_english_lines() -> None:
    def subject(step: Step, days_left: int) -> str:
        return render_licence_warning(step, replace(FACTS, days_left=days_left))[0]

    assert subject("d30", 30) == "Project 3D AI licence ends in 30 days"
    assert subject("d14", 14) == "Project 3D AI licence ends in 14 days"
    assert subject("d7", 7) == "Project 3D AI licence ends in 7 days"
    assert subject("d7", 1) == "Project 3D AI licence ends in 1 day"
    assert subject("d0", 0) == "Project 3D AI licence ends today"
    assert (
        subject("grace_start", -1) == "Project 3D AI licence has ended: 30-day grace period started"
    )
    assert (
        subject("grace_end", -31)
        == "Project 3D AI is now read-only: new deadlines are no longer tracked"
    )


@pytest.mark.parametrize("step", STEPS)
def test_every_body_holds_both_languages_and_what_read_only_means(step: Step) -> None:
    subject, text, html = render_licence_warning(step, FACTS)
    assert "\n" not in subject
    for body in (text, html):
        assert "New deadlines are no longer tracked." in body
        assert AR_NO_NEW_DEADLINES in body
        assert "31 Dec 2026" in body  # the end date, Gregorian and Hijri
        assert "31 ديسمبر 2026م" in body
        assert "https://bina.example.com/en/admin/licence" in body
        assert "https://bina.example.com/ar/admin/licence" in body
    assert 'dir="rtl"' in html
    assert "<html" in html


def test_grace_dates_come_from_the_licence() -> None:
    _, text, _ = render_licence_warning("grace_start", FACTS)
    assert "30 Jan 2027" in text  # the last day of the grace period: ends_on + 30 days


def test_html_escapes_the_link() -> None:
    facts = replace(FACTS, public_app_url='https://bina.example.com/"><script>x</script>')
    _, _, html = render_licence_warning("d7", facts)
    assert "<script>" not in html
