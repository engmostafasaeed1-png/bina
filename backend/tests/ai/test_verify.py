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
]


@pytest.mark.parametrize("sample", _SAMPLES)
def test_normalise_is_idempotent(sample: str) -> None:
    once = normalise(sample)
    assert normalise(once) == once


def test_normalise_rules() -> None:
    assert normalise("A  B\n\tC") == "a b c"
    assert normalise("con-\ntract") == "contract"
    assert normalise("a - b") == "a - b"
    assert normalise("“x” ‘y’") == "\"x\" 'y'"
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
