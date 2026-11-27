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
    "end. ; , : \u201cquote\u201d, 1\u066c000 \u00ab x \u00bb",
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
