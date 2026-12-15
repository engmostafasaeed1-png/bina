"""Reminder email rendering: only the allowed fields, escaped, one-line subject, RTL Arabic."""

import uuid
from dataclasses import replace
from datetime import date

import pytest

from app.notices.email_templates import (
    ReminderContext,
    days_phrase_ar,
    days_phrase_en,
    render_reminder,
)

CLOCK = uuid.UUID("11111111-2222-3333-4444-555555555555")
CTX = ReminderContext(
    clock_id=CLOCK,
    step="d7",
    title="Notice of Claim",
    clause_ref="20.2.1",
    due_date=date(2027, 3, 31),
    days_left=7,
    owner_name="Omar Owner",
    public_app_url="https://bina.example/",
)


def test_english_reminder_has_the_allowed_fields() -> None:
    subject, text, html = render_reminder(CTX, "en")

    assert subject == "Reminder: 20.2.1 Notice of Claim – 7 days left"
    assert "Due: 31 Mar 2027 (23 Shawwal 1448)" in text  # Gregorian, then Umm al-Qura
    assert "Owner: Omar Owner" in text
    assert "https://bina.example/en/notices/11111111-2222-3333-4444-555555555555" in text
    assert '<html lang="en" dir="ltr">' in html
    assert 'href="https://bina.example/en/notices/11111111-2222-3333-4444-555555555555"' in html


def test_arabic_reminder_is_rtl_with_arabic_dates() -> None:
    subject, text, html = render_reminder(CTX, "ar")

    assert subject == "تذكير: 20.2.1 Notice of Claim – المتبقي 7 أيام"
    assert "31 مارس 2027م" in text and "1448هـ" in text
    assert '<html lang="ar" dir="rtl">' in html
    assert '<body dir="rtl"' in html
    assert "https://bina.example/ar/notices/" in text


def test_values_are_html_escaped() -> None:
    evil = replace(
        CTX,
        title='<script>alert("x")</script> & co',
        owner_name="<b>Owner</b>",
        clause_ref='20.1"><img src=x>',
    )
    _, text, html = render_reminder(evil, "en")

    assert "<script>" not in html and "<b>Owner</b>" not in html and "<img" not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; co" in html
    assert "&lt;b&gt;Owner&lt;/b&gt;" in html
    assert "<script>" in text  # plain text is not HTML; it goes out as text/plain


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_subject_has_no_line_breaks(lang: str) -> None:
    evil = replace(CTX, title="Notice\r\nBcc: victim@example.com of Claim")
    subject, _, _ = render_reminder(evil, lang)  # type: ignore[arg-type]

    assert "\r" not in subject and "\n" not in subject and " " not in subject
    assert "Notice Bcc: victim@example.com of Claim" in subject


def test_new_deadline_already_overdue_says_overdue_in_both_languages() -> None:
    late = replace(CTX, step="new_deadline", days_left=-3)

    en_subject, en_text, _ = render_reminder(late, "en")
    ar_subject, ar_text, _ = render_reminder(late, "ar")

    assert en_subject == "New deadline: 20.2.1 Notice of Claim – overdue by 3 days"
    assert "Time: overdue by 3 days" in en_text and "left" not in en_text
    assert ar_subject == "موعد نهائي جديد: 20.2.1 Notice of Claim – متأخر منذ 3 أيام"
    assert "المتبقي" not in ar_text


def test_overdue_step_and_due_today() -> None:
    assert render_reminder(replace(CTX, step="overdue", days_left=-1), "en")[0] == (
        "Overdue: 20.2.1 Notice of Claim – overdue by 1 day"
    )
    assert days_phrase_en(0) == "due today"
    assert days_phrase_ar(0) == "مستحق اليوم"


@pytest.mark.parametrize(
    ("days", "en", "ar"),
    [
        (1, "1 day left", "المتبقي يوم واحد"),
        (2, "2 days left", "المتبقي يومان"),
        (3, "3 days left", "المتبقي 3 أيام"),
        (14, "14 days left", "المتبقي 14 يومًا"),
        (100, "100 days left", "المتبقي 100 يوم"),
        (-2, "overdue by 2 days", "متأخر منذ يومين"),
        (-11, "overdue by 11 days", "متأخر منذ 11 يومًا"),
    ],
)
def test_days_phrases(days: int, en: str, ar: str) -> None:
    assert days_phrase_en(days) == en
    assert days_phrase_ar(days) == ar


def test_context_has_only_the_allowed_fields() -> None:
    """Contract text, letter text and citations have no way into an email."""
    assert set(ReminderContext.__dataclass_fields__) == {
        "clock_id",
        "step",
        "title",
        "clause_ref",
        "due_date",
        "days_left",
        "immediate",
        "owner_name",
        "public_app_url",
    }
