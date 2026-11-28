"""``normalise`` and ``find_quote``: a quote passes only if its text is really on the page."""

import pytest

from app.ai.verify import MIN_QUOTE_CHARS, find_quote, normalise

P1 = "Article 1. The Contractor shall complete the Works within the Time for Completion."
P2 = "Article 2. The Employer shall pay each interim certificate within 56 days of receipt."
P3 = "Article 3. Any dispute shall be referred to the Dispute Adjudication Board first."
PAGES = [P1, P2, P3]

Q2 = "The Employer shall pay each interim certificate within 56 days"


def test_exact_quote_found_on_its_page() -> None:
    assert find_quote(Q2, PAGES, 2) == (2, 2)


def test_quote_cited_one_page_off_is_found_two_off_is_not() -> None:
    assert find_quote(Q2, PAGES, 1) == (2, 2)
    assert find_quote(Q2, PAGES, 3) == (2, 2)
    q1 = "The Contractor shall complete the Works within the Time"
    assert find_quote(q1, PAGES, 1) == (1, 1)
    assert find_quote(q1, PAGES, 3) is None


def test_extra_spaces_line_break_hyphen_and_curly_quotes() -> None:
    pages = ["The “Works” means the\nconstruc-\ntion described in the Con-\ntract documents."]
    assert find_quote('The  "Works"   means the construction described', pages, 1) == (1, 1)
    assert find_quote("construction described in the Contract documents", pages, 1) == (1, 1)


def test_quote_wrapped_in_curly_quotes_by_the_model() -> None:
    assert find_quote(f"“{Q2}”", PAGES, 2) == (2, 2)
    assert find_quote(f"‘{Q2}’", PAGES, 2) == (2, 2)
    assert find_quote(f"«{Q2}»", PAGES, 2) == (2, 2)


def test_curly_quotes_and_dashes_inside_quote_match_plain_page() -> None:
    pages = ['The Employer\'s "Representative" acts for the Employer - never the Contractor.']
    quote = "The Employer’s “Representative” acts for the Employer – never"
    assert find_quote(quote, pages, 1) == (1, 1)


def test_letter_case_ignored() -> None:
    assert find_quote(Q2.upper(), PAGES, 2) == (2, 2)
    assert find_quote(Q2.lower(), PAGES, 2) == (2, 2)


AR_PAGE = "المادة ٥: يلتزم المقاول بإنجاز الأعمال خلال ١٢٠ يوما من تاريخ تسلم الموقع."


def test_arabic_variants_match() -> None:
    # The quote has diacritics, tatweel, hamza-less alef, ASCII digits; the page has none of them.
    quote = "يَلْتَزِمُ المقـاول بإنجاز الأعمال خلال 120 يومًا من تاريخ تسلم الموقع"
    assert find_quote(quote, [AR_PAGE], 1) == (1, 1)
    assert find_quote("الماده 5: يلتزم المقاول بانجاز الاعمال خلال", [AR_PAGE], 1) == (1, 1)
    assert find_quote("يلتزم المقاول بإنجاز الأعمال خلال ١٢٠ يوما", [AR_PAGE], 1) == (1, 1)


def test_arabic_alef_maqsura_and_ta_marbuta() -> None:
    page = ["يحق للمقاولة تمديد المدة إلى حين صدور شهادة الاستلام النهائية"]
    assert find_quote("يحق للمقاولة تمديد المدة الي حين صدور شهاده الاستلام", page, 1) == (1, 1)


def test_arabic_different_word_not_found() -> None:
    quote = "يلتزم المقاول بإنجاز الأعمال خلال ١٢٠ شهرا من تاريخ تسلم الموقع"
    assert find_quote(quote, [AR_PAGE], 1) is None


def test_digits_both_directions() -> None:
    base = "The Contractor shall notify the Engineer within {} days after the event."
    page_ascii = [base.format("28")]
    page_indic = [base.format("٢٨")]
    page_eastern = [base.format("۲۸")]
    q_ascii = "notify the Engineer within 28 days after"
    q_indic = "notify the Engineer within ٢٨ days after"
    for pages in (page_ascii, page_indic, page_eastern):
        assert find_quote(q_ascii, pages, 1) == (1, 1)
        assert find_quote(q_indic, pages, 1) == (1, 1)
    assert find_quote("notify the Engineer within 29 days after", page_ascii, 1) is None


def test_one_changed_word_not_found() -> None:
    assert find_quote(Q2.replace("pay", "refuse"), PAGES, 2) is None
    assert find_quote(Q2.replace("56", "57"), PAGES, 2) is None


def test_paraphrase_not_found() -> None:
    quote = "The Employer must settle every interim certificate within 56 days"
    assert find_quote(quote, PAGES, 2) is None


def test_ellipsis_in_the_middle_does_not_match() -> None:
    assert find_quote("The Employer shall pay … within 56 days of receipt", PAGES, 2) is None
    assert find_quote("The Employer shall pay ... within 56 days of receipt", PAGES, 2) is None
    pages = ["The Employer shall pay ... within 56 days of receipt of the invoice."]
    assert find_quote("The Employer shall pay ... within 56 days of receipt", pages, 1) == (1, 1)


def test_short_quote_rejected() -> None:
    q19 = "a" * (MIN_QUOTE_CHARS - 1)
    assert find_quote(q19, [q19 + " and more text"], 1) is None
    q20 = "a" * MIN_QUOTE_CHARS
    assert find_quote(q20, [q20], 1) == (1, 1)


def test_length_is_measured_after_normalisation() -> None:
    # 26 raw characters, 18 after whitespace collapse and trimming.
    assert find_quote("  The   Employer   shall  ", PAGES, 2) is None


def test_empty_and_blank_quote_none() -> None:
    assert find_quote("", PAGES, 2) is None
    assert find_quote("   \n\t ", PAGES, 2) is None


def test_no_pages_none() -> None:
    assert find_quote(Q2, [], 1) is None


def test_page_out_of_range_none() -> None:
    assert find_quote(Q2, PAGES, 0) is None
    assert find_quote(Q2, PAGES, 4) is None
    assert find_quote(Q2, PAGES, -1) is None


def test_quote_across_two_pages_returns_both() -> None:
    pages = [
        "Preamble text. The Contractor shall indemnify the Employer against all claims",
        "arising from the Works, save to the extent caused by the Employer. Next sentence.",
        "Unrelated page about payment terms and retention money.",
    ]
    quote = "indemnify the Employer against all claims arising from the Works"
    assert find_quote(quote, pages, 1) == (1, 2)
    assert find_quote(quote, pages, 2) == (1, 2)
    assert find_quote(quote, pages, 3) is None  # page 3 is not next to the pair


def test_quote_across_pages_cited_on_second_page() -> None:
    pages = [
        "Intro. The Employer may terminate this Contract if the Contractor",
        "fails to proceed with due diligence.",
    ]
    quote = "may terminate this Contract if the Contractor fails to proceed"
    assert find_quote(quote, pages, 2) == (1, 2)
    assert find_quote(quote, pages, 1) == (1, 2)


def test_single_page_hit_preferred_over_neighbours() -> None:
    assert find_quote("shall complete the Works within", [P1, P1], 2) == (2, 2)


def test_mixed_arabic_and_english_page() -> None:
    pages = ["Clause 4 — البند ٤: The Contractor shall provide a performance bond."]
    assert find_quote("البند 4: the contractor shall provide a performance bond", pages, 1) == (
        1,
        1,
    )


_SAMPLES = [
    "",
    "  Mixed   CASE\ttext\n\nwith  breaks ",
    "construc-\ntion and con-\r\ntract, well-known; self ‐\n made",
    "“quoted” ‘single’ – dash — em − minus",
    "يَلْتَزِمُ المقـاول بإنجاز الأعمال خلال ١٢٠ يومًا ة ى أ إ آ ٱ",
    "۱۲۳ ١٢٣ 123",
    "ﬁnance ½ ① ＡＢ é",
    "­ soft­hyphen ​zero‍width ‏mark",
    "İstanbul STRASSE Straße ΣΙΣΥΦΟΣ",
    "a-\n-\nb a-\nb-\nc - \n x",
    "““ nested ”” « guillemets »",
    "x -\ny a-\n\nb",
    "5-\n10 well-\nknown re-sign a\u2013b 5\u201310 a\u2014\nb",
    "\u0643\ufe70\u062a\u0628 \u0624 \u0626 \u060c\u061b\u061f\u066a\u066b\u066c x\u00b2\u2074",
    'a\u200bb \u00ad\n- -\n- a"-"b a-"\n"b',
    "10⁵⁶ x¹ 5₂ [ • - 5 ^ 10^5",
    "end. ; , : \u201cquote\u201d, 1\u066c000 \u00ab x \u00bb",
    "10\u2075\u2076 x\u00b9 5\u2082 [ \u2022 - 5 ^ 10^5 \u2080\u00b2",
    "\u0661\u0660\u2075 un-\n10\u2075-\n\u2076",
    "m\u00b2 Km\u00b3 M/S\u00b2 in\u00b9 farm\u00b2 m^3 5\u2013\n10 10:30 1 000 10%-15%",
]


@pytest.mark.parametrize("sample", _SAMPLES)
def test_normalise_is_idempotent(sample: str) -> None:
    once = normalise(sample)
    assert normalise(once) == once


def test_normalise_rules() -> None:
    assert normalise("A  B\n\tC") == "a b c"
    assert normalise("con-\ntract") == "contract"
    assert normalise("a - b") == "a - b"
    assert normalise("“x” ‘y’") == "x 'y'"
    assert normalise("–—") == "--"
    assert normalise("أإآٱ") == "ا" * 4
    assert normalise("ىة") == "يه"
    assert normalise("َـٰ") == ""
    assert normalise("٠١۲۳") == "0123"


def test_soft_hyphen_and_invisible_marks() -> None:
    assert normalise("con\u00ad\ntract") == "contract"
    assert normalise("con\u00adtract") == "contract"
    assert normalise("a\u200fb\u200cc") == "abc"
    assert normalise("well\u2013\nknown") == "well- known"  # an en dash is not a hyphenation


# ---- Round 1 review findings -------------------------------------------------------------


def test_mid_word_start_is_not_a_match() -> None:
    page = ["Any untimely notice shall be void."]
    assert find_quote("timely notice shall be void", page, 1) is None
    page = ["The nonrefundable deposit shall be retained."]
    assert find_quote("refundable deposit shall be retained", page, 1) is None
    assert find_quote("nonrefundable deposit shall be retained", page, 1) == (1, 1)


def test_mid_word_end_is_not_a_match() -> None:
    page = ["The Contractor shall repay each instalment promptly."]
    assert find_quote("shall repay each instal", page, 1) is None


def test_digits_across_line_break_keep_the_hyphen() -> None:
    page = ["within 5-\n10 days of the notice"]
    assert find_quote("within 5-10 days of the notice", page, 1) == (1, 1)
    assert find_quote("within 510 days of the notice", page, 1) is None


def test_letter_hyphen_variants_all_match() -> None:
    for page_text in ("a well-\nknown contractor shall", "a well-known contractor shall"):
        for quote in ("a well-known contractor shall", "a wellknown contractor shall"):
            assert find_quote(quote, [page_text], 1) == (1, 1)
    assert find_quote("a re-sign notice here", ["a resign notice here"], 1) == (1, 1)


def test_closing_full_stop_added_by_model() -> None:
    page = ["The Employer shall pay within 56 days of receipt."]
    assert find_quote("The Employer shall pay within 56 days.", page, 1) == (1, 1)
    assert find_quote("The Employer shall pay within 56 days of receipt.", page, 1) == (1, 1)
    assert find_quote("; The Employer shall pay within 56 days,", page, 1) == (1, 1)
    assert find_quote("The Employer shall pay within 57 days.", page, 1) is None


def test_arabic_comma_and_semicolon() -> None:
    page = ["المقاول، والمالك والمهندس؛ وفق العقد"]
    assert find_quote("المقاول, والمالك والمهندس; وفق العقد", page, 1) == (1, 1)
    page = ["the Contractor، the Employer and the Engineer"]
    assert find_quote("the Contractor, the Employer and the Engineer", page, 1) == (1, 1)


def test_double_quotes_inside_the_quote_or_page_ignored() -> None:
    page = ["the “Works” means the construction"]
    assert find_quote("the Works means the construction", page, 1) == (1, 1)
    plain = ["the Works means the construction"]
    assert find_quote('the "Works" means the construction', plain, 1) == (1, 1)


def test_apostrophes_survive() -> None:
    page = ["the Employer’s Representative acts"]
    assert find_quote("the Employers Representative acts", page, 1) is None
    assert find_quote("the Employer's Representative acts", page, 1) == (1, 1)


def test_arabic_hamza_seats_agree() -> None:
    page = ["مسئولية المقاول عن الأعمال"]
    assert find_quote("مسؤولية المقاول عن الأعمال", page, 1) == (1, 1)


def test_ala_and_ali_match() -> None:
    quote = "يجب على المقاول إخطار المهندس"
    assert find_quote(quote, ["يجب علي المقاول إخطار المهندس"], 1) == (1, 1)


def test_arabic_thousands_separators() -> None:
    arabic = "a sum of ١٬٠٠٠٬٠٠٠ riyals only"
    assert find_quote("a sum of 1,000,000 riyals only", [arabic], 1) == (1, 1)
    assert find_quote(arabic, ["a sum of 1,000,000 riyals only"], 1) == (1, 1)
    decimal = ["a sum of ١٫٥ riyals only"]
    assert find_quote("a sum of 1.5 riyals only", decimal, 1) == (1, 1)


def test_quote_across_page_break_with_hyphenated_word() -> None:
    quote = "The Contractor shall indemnify the Employer"
    pages = ["Preamble. The Contractor shall indem-", "nify the Employer against all claims. End."]
    assert find_quote(quote, pages, 1) == (1, 2)
    pages = [
        "Intro.",
        "Preamble. The Contractor shall indem-\n",
        "\nnify the Employer against claims.",
    ]
    assert find_quote(quote, pages, 2) == (2, 3)


def test_zero_width_space_is_a_space() -> None:
    page = ["The Employer shall​pay the Contractor promptly"]
    assert find_quote("shall pay the Contractor", page, 1) == (1, 1)
    assert normalise("a‏b‌c") == "abc"


def test_arabic_presentation_diacritic_inside_word() -> None:
    assert normalise("كﹰتب") == "كتب"
    assert normalise("كﱞتب") == "كتب"
    assert normalise("كٟتب") == "كتب"


def test_footnote_markers_do_not_become_digits() -> None:
    page = ["The Works shall be completed¹ within the Time for Completion."]
    assert find_quote("completed within the Time for Completion", page, 1) == (1, 1)
    assert normalise("x² y⁴ z₃") == "x y z"


def test_boilerplate_on_every_page_matches_stated_page() -> None:
    line = "All rights reserved. This document is confidential to the parties."
    pages = [line, line, line]
    assert find_quote(line, pages, 2) == (2, 2)
    assert find_quote(line, pages, 3) == (3, 3)


def test_quote_only_punctuation_is_none() -> None:
    assert find_quote("." * 25, ["." * 30], 1) is None
    assert find_quote('"; , . ; , : "' * 3, PAGES, 1) is None


def test_digits_adjacent_to_letters_are_word_characters() -> None:
    long_ab = ["as stated in clause 14ab applies"]
    short_a = ["as stated in clause 14a applies"]
    assert find_quote("as stated in clause 14a applies", long_ab, 1) is None
    assert find_quote("as stated in clause 14ab applies", short_a, 1) is None
    assert find_quote("as stated in clause 14a applies", short_a, 1) == (1, 1)


def test_word_boundary_on_joined_pages() -> None:
    pages = ["Preamble. The Contractor shall notify the", "Engineer immediately. End."]
    assert find_quote("shall notify the Engineer imm", pages, 1) is None
    assert find_quote("shall notify the Engineer immediately", pages, 1) == (1, 2)


# ---- Round 2 review findings -------------------------------------------------------------


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        (
            "The advance payment shall be 10.",
            "The advance payment shall be 10.5 percent of the Contract Price.",
        ),
        (
            "the Employer shall pay the sum of 1,000.",
            "the Employer shall pay the sum of 1,000,000 riyals.",
        ),
        ("the Contractor shall respond within 5", "the Contractor shall respond within 5-10 days"),
        ("5 degrees Celsius is the minimum", "a temperature of -5 degrees Celsius is the minimum"),
        ("5 days of receipt of the invoice", "payable within 1.5 days of receipt of the invoice"),
        ("000 riyals shall be paid at once", "a sum of 1,000,000 riyals shall be paid at once"),
        ("10 days of the notice shall apply", "within 5-10 days of the notice shall apply"),
        (
            "1 of the Conditions of Contract",
            "as stated in Clause 20.1 of the Conditions of Contract",
        ),
        ("5 of the Conditions of Contract", "as stated in 14/5 of the Conditions of Contract"),
        ("٥ أيام من تاريخ الاستلام الفعلي", "خلال ١٫٥ أيام من تاريخ الاستلام الفعلي"),
        ("penalty of 10 riyals per day", "penalty of 10⁵ riyals per day"),
    ],
)
def test_number_edges_are_part_of_the_number(quote: str, page: str) -> None:
    assert find_quote(quote, [page], 1) is None


def test_number_edge_controls_still_match() -> None:
    page = ["The advance payment shall be 10. The Contractor shall provide a bond."]
    assert find_quote("The advance payment shall be 10.", page, 1) == (1, 1)
    page = ["The Employer shall pay within 28 days, unless the Engineer objects."]
    assert find_quote("The Employer shall pay within 28 days", page, 1) == (1, 1)
    page = ["20.1 The Contractor shall carry out the Works.\n20.2 Next."]
    assert find_quote("20.1 The Contractor shall carry out the Works", page, 1) == (1, 1)
    page = ["paid the sum of 1,000,000 riyals at once"]
    assert find_quote("paid the sum of 1,000,000", page, 1) == (1, 1)
    page = ["a temperature of -5 degrees Celsius is the minimum"]
    assert find_quote("-5 degrees Celsius is the minimum", page, 1) == (1, 1)
    page = ["the Contractor shall respond within 5 days"]
    assert find_quote("the Contractor shall respond within 5", page, 1) == (1, 1)


def test_minus_sign_is_part_of_the_number() -> None:
    page = ["a temperature of 5 degrees Celsius is the minimum"]
    assert find_quote("-5 degrees Celsius is the minimum", page, 1) is None


def test_superscript_digit_after_a_digit_is_a_power() -> None:
    assert normalise("10⁵") == "10^5"
    assert normalise("10⁵⁶ x₂") == "10^56 x"
    page = ["the Contractor¹ shall pay the Employer"]
    assert find_quote("the Contractor shall pay", page, 1) == (1, 1)


@pytest.mark.parametrize(
    ("quote", "pages"),
    [
        ("timely notice shall be void", ["Any un-", "timely notice shall be void."]),
        (
            "refundable deposit shall be retained",
            ["The non-", "refundable deposit shall be retained."],
        ),
        ("10 days of the notice shall apply", ["within 5-", "10 days of the notice shall apply"]),
        ("Contractor shall pay the Employer", ["the Sub-", "Contractor shall pay the Employer"]),
    ],
)
def test_word_glued_across_page_start_is_refused(quote: str, pages: list[str]) -> None:
    assert find_quote(quote, pages, 2) is None


def test_word_glued_across_page_end_is_refused() -> None:
    pages = ["Preamble. The Contractor shall pay the Sub-", "Contractor monthly."]
    assert find_quote("The Contractor shall pay the Sub", pages, 1) is None
    pages = ["Preamble. The Contractor shall pay the Sub­", "Contractor monthly."]
    assert find_quote("The Contractor shall pay the Sub", pages, 1) is None


def test_genuine_full_quote_across_a_hyphenated_page_break() -> None:
    pages = ["Any un-", "timely notice shall be void."]
    assert find_quote("Any untimely notice shall be void", pages, 1) == (1, 2)
    assert find_quote("Any untimely notice shall be void", pages, 2) == (1, 2)


def test_page_start_match_is_fine_when_previous_page_does_not_end_in_a_hyphen() -> None:
    pages = ["The previous page ends here.", "timely notice shall be void."]
    assert find_quote("timely notice shall be void", pages, 2) == (2, 2)
    pages = ["Spaced hyphen -", "timely notice shall be void."]
    assert find_quote("timely notice shall be void", pages, 2) == (2, 2)


def test_trimmed_brackets_bullets_and_list_dash() -> None:
    page = ["the Employer shall pay the retention within 28 days of the certificate."]
    assert find_quote("[the Employer shall pay the retention]", page, 1) == (1, 1)
    assert find_quote("(the Employer shall pay the retention)", page, 1) == (1, 1)
    assert find_quote("• the Employer shall pay the retention", page, 1) == (1, 1)
    page = ["the Employer shall pay the sum of money due."]
    assert find_quote("- the Employer shall pay the sum", page, 1) == (1, 1)
    assert find_quote("– the Employer shall pay the sum", page, 1) == (1, 1)


# ---- Round 3 review findings -------------------------------------------------------------

_THREE = ["Next page text."]


@pytest.mark.parametrize(
    ("quote", "pages", "cited"),
    [
        (
            "Contractor shall pay the Employer",
            ["the Sub-", "Contractor shall pay the Employer", "Other text follows here."],
            2,
        ),
        (
            "timely notice shall be void",
            ["Any un-", "timely notice shall be void.", "Next page text."],
            2,
        ),
        (
            "10 days of the notice shall apply",
            ["within 5-", "10 days of the notice shall apply", "Next page text."],
            2,
        ),
        (
            "The Contractor shall pay the Sub",
            ["Intro page text.", "The Contractor shall pay the Sub-", "Contractor monthly."],
            2,
        ),
        (
            "The Contractor shall pay the Sub",
            ["Intro page text.", "The Contractor shall pay the Sub-", "Contractor monthly."],
            1,
        ),
        # four pages: glue before and after the window
        (
            "timely notice shall be void",
            ["First page.", "Any un-", "timely notice shall be void.", "Last page text."],
            3,
        ),
        (
            "timely notice shall be void",
            ["First page.", "Any un-", "timely notice shall be void.", "Last page text."],
            2,
        ),
        (
            "The Contractor shall pay the Sub",
            ["First page.", "Intro.", "The Contractor shall pay the Sub-", "Contractor monthly."],
            2,
        ),
        (
            "The Contractor shall pay the Sub",
            ["First page.", "Intro.", "The Contractor shall pay the Sub-", "Contractor monthly."],
            4,
        ),
        # rule F: dashes and U+2011 glue
        (
            "10 days of the notice shall apply",
            ["within 5–", "10 days of the notice shall apply"],
            2,
        ),
        (
            "10 days of the notice shall apply",
            ["within 5—", "10 days of the notice shall apply"],
            2,
        ),
        (
            "10 days of the notice shall apply",
            ["within 5−", "10 days of the notice shall apply"],
            2,
        ),
        (
            "10 days of the notice shall apply",
            ["within 5‒", "10 days of the notice shall apply"],
            2,
        ),
        (
            "10 days of the notice shall apply",
            ["within 5‑", "10 days of the notice shall apply"],
            2,
        ),
        ("timely notice shall be void", ["Any un‑", "timely notice shall be void."], 2),
    ],
)
def test_glue_at_window_edges_is_refused(quote: str, pages: list[str], cited: int) -> None:
    assert find_quote(quote, pages, cited) is None


def test_glued_controls_across_three_and_four_pages() -> None:
    pages = ["Any un-", "timely notice shall be void.", "Next page text."]
    quote = "Any untimely notice shall be void"
    assert find_quote(quote, pages, 1) == (1, 2)
    assert find_quote(quote, pages, 2) == (1, 2)
    assert find_quote(quote, pages, 3) is None
    pages = ["First page.", "Any un-", "timely notice shall be void.", "Last page text."]
    assert find_quote(quote, pages, 2) == (2, 3)
    assert find_quote(quote, pages, 3) == (2, 3)
    pages = ["Intro.", "The Contractor shall pay the Sub-", "Contractor monthly.", "Last."]
    assert find_quote("The Contractor shall pay the Subcontractor", pages, 2) == (2, 3)


def test_joined_match_wholly_inside_one_page_is_not_a_joined_match() -> None:
    pages = ["Intro. The Employer shall pay the retention within 28 days.", "Next page here."]
    assert find_quote("The Employer shall pay the retention", pages, 1) == (1, 1)
    # Cited as page 3 (two pages away from page 1) it must not be found through a join either.
    pages = ["Intro. The Employer shall pay the retention.", "Middle page.", "Last page."]
    assert find_quote("The Employer shall pay the retention", pages, 3) is None


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("the site shall open within 10", "the site shall open within 10:30 hours"),
        ("2:4 concrete mix ratio shall be used", "a 1:2:4 concrete mix ratio shall be used"),
        ("the retention shall be 10%", "the retention shall be 10%-15% of each payment"),
        ("the retention shall be 10%", "the retention shall be 10%–15% of each payment"),
        ("10 من قيمة العقد الاجمالية للمشروع", "المقاول %10 من قيمة العقد الاجمالية للمشروع"),
        ("the panel size shall be 10", "the panel size shall be 10×20 m"),
        ("20 m panel size shall be used", "the panel size 10×20 m panel size shall be used"),
        ("the price shall be SAR 1 000", "the price shall be SAR 1 000 000"),
        ("the price shall be SAR 1 000", "the price shall be SAR 1 000 000"),
        ("000 riyals shall be paid at once", "a sum of 1 000 000 riyals shall be paid at once"),
    ],
)
def test_more_number_shapes(quote: str, page: str) -> None:
    assert find_quote(quote, [page], 1) is None


def test_more_number_shapes_controls() -> None:
    page = ["the site shall open within 10 hours and 30 minutes"]
    assert find_quote("the site shall open within 10", page, 1) == (1, 1)
    page = ["the retention shall be 10% of each payment"]
    assert find_quote("the retention shall be 10%", page, 1) == (1, 1)
    page = ["the retention shall be 10%, then reduced"]
    assert find_quote("the retention shall be 10%", page, 1) == (1, 1)
    page = ["the Contractor shall respond within 28 days 100 percent of the time"]
    assert find_quote("the Contractor shall respond within 28 days", page, 1) == (1, 1)
    page = ["the price shall be SAR 1 000 payable monthly"]
    assert find_quote("the price shall be SAR 1 000", page, 1) == (1, 1)


@pytest.mark.parametrize(
    ("quote", "pages", "cited"),
    [
        (
            "the Contractor shall respond within 5",
            ["the Contractor shall respond within 5", "-10 days of notice"],
            1,
        ),
        (
            "the Contractor shall respond within 5",
            ["the Contractor shall respond within 5", "–10 days"],
            1,
        ),
        (
            "a sum of one million riyals, 1,000",
            ["a sum of one million riyals, 1,000", ".5 more"],
            1,
        ),
        (
            "000 riyals shall be paid at once",
            ["a sum of 1,000,", "000 riyals shall be paid at once"],
            2,
        ),
        (
            "1 of the Conditions of Contract",
            ["as in Clause 20.", "1 of the Conditions of Contract"],
            2,
        ),
        (
            "5 of the Conditions of Contract",
            ["as in Clause 14/", "5 of the Conditions of Contract"],
            2,
        ),
    ],
)
def test_number_continued_over_a_page_break_is_refused(
    quote: str, pages: list[str], cited: int
) -> None:
    assert find_quote(quote, pages, cited) is None


def test_number_page_break_controls() -> None:
    pages = ["the Contractor shall respond within 5", "days of the notice"]
    assert find_quote("the Contractor shall respond within 5", pages, 1) == (1, 1)
    pages = ["as in the Clause.", "1 of the Conditions of Contract"]
    assert find_quote("1 of the Conditions of Contract", pages, 2) == (
        2,
        2,
    )  # no digit before the stop


def test_unit_superscripts_stay_distinct() -> None:
    m3 = ["the rate is SAR 50 per m³ of concrete"]
    m2 = ["the rate is SAR 50 per m² of concrete"]
    quote = "the rate is SAR 50 per m³ of concrete"
    assert find_quote(quote, m2, 1) is None
    assert find_quote(quote, m3, 1) == (1, 1)
    assert find_quote("the rate is SAR 50 per m^3 of concrete", m3, 1) == (1, 1)
    assert find_quote("the rate is SAR 50 per m3 of concrete", m3, 1) is None  # accepted reject
    assert normalise("m² km³ M/S² in¹ 10⁵") == "m^2 km^3 m/s^2 in 10^5"
    assert normalise("farm² and word¹") == "farm and word"


def test_quote_longer_than_the_cap_is_none() -> None:
    long_page = "word " * 600
    ok = ("word " * 399).strip()
    assert len(ok) < 2000
    assert find_quote(ok, [long_page], 1) == (1, 1)
    too_long = ("word " * 401).strip()
    assert len(too_long) > 2000
    assert find_quote(too_long, [long_page], 1) is None


def test_footnote_after_the_word_in_is_deleted() -> None:
    pages = ["shall be paid in¹ full within 28 days"]
    assert find_quote("shall be paid in full within 28 days", pages, 1) == (1, 1)


def test_invisible_characters_at_a_page_edge_still_count_as_glue() -> None:
    pages = ["the Sub-‎", "Contractor shall pay the Employer monthly"]
    assert find_quote("Contractor shall pay the Employer", pages, 2) is None
    pages = ["the Sub-﻿​", "Contractor shall pay the Employer monthly"]
    assert find_quote("Contractor shall pay the Employer", pages, 2) is None
    pages = ["Contractor shall pay the Sub-", "‏​contractor in full"]
    assert find_quote("Contractor shall pay the Sub", pages, 1) is None


def test_glue_is_checked_against_the_nearest_non_empty_page() -> None:
    pages = ["Any un-", "   ", "timely notice shall be void.", "Last."]
    assert find_quote("timely notice shall be void", pages, 3) is None
    pages = ["First.", "notice shall be given within 28 days of un-", "\n ‎", "timely acts"]
    assert find_quote("notice shall be given within 28 days of un", pages, 2) is None
