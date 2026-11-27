"""Check that a quote an AI model gave really appears in the document, near the cited page.

Matching is exact, word-bounded substring matching on normalised text. Normalising only absorbs
differences of typography (case, spacing, quote, dash and hyphenation styles, trailing
punctuation) and of Arabic spelling variants, diacritics and digit style; it never ignores or
reorders words, and the match must start and end on a word boundary (a number is one word:
``10`` does not match inside ``10.5``, ``1,000,000``, ``5-10`` or ``10:30``).

Known limits:

1. Page headers, footers and page numbers between two pages defeat both the glue check and the
   joined search: a word hyphenated across such a break is not seen as glued, and a quote that
   runs over it is not found.
2. Glue across a page break is looked for on the nearest non-empty neighbouring page only.
3. The number guards cover operators written without spaces only. A spaced ``%``, ``x`` or
   ``×``, ``-`` or ``:`` after a number does not stop a match; ``‰`` and ``°`` are not guarded;
   and at a page break only ``-``, ``.``, ``,`` and ``/`` are checked.
4. A quote ending in a letter matches before a power sign (``10 m`` matches ``10 m²``). Plain
   ``m2`` and ``m3``, and ``㎡`` and ``㎥``, do not match ``m²`` and ``m³``. A superscript or
   subscript digit after a letter is deleted as a footnote marker.
5. The joined search covers only the cited page with its neighbour on each side.
6. A quote starting with a digit is refused across a page break when the previous page ends
   a sentence with a number, and the guards for thousands grouped with spaces refuse a quote
   ending ``Clause 5`` where the page reads ``Clause 5 200 metres``.
7. Quotes must be 20 to 2,000 characters long after normalising.
8. Accepted looseness: ``re-sign`` matches ``resign``; double quotes are ignored; Arabic letter
   variants are unified. Not matched: ``CO₂`` and ``CO2``; a quote that drops a leading ``و``;
   ``28 days`` and ``28-day``.
"""

import re
import unicodedata
from typing import Final

MIN_QUOTE_CHARS: Final = 20
MAX_QUOTE_CHARS: Final = 2000

# Trimmed from both ends of a normalised quote: the quote marks, sentence punctuation, brackets
# and bullets a model adds around what it copies. The length limits apply after this.
_QUOTE_TRIM: Final = " \t\n'\".,;:()[]{}•·*▪‣"

_HYPHENS: Final = r"\-‐­"  # hyphen-minus, hyphen (U+2011 becomes this), soft hyphen
_LINE_BREAK: Final = r"(?:\r\n|[\n\r  \x0b\x0c])"
_LETTER = re.compile(r"[^\W\d_]")

# A word or number broken at a line end: a letter on each side loses hyphen and break; any other
# pair (digits, a digit and a letter) keeps the hyphen and loses only the break.
_HYPHEN_AT_BREAK = re.compile(rf"(\w)[{_HYPHENS}][ \t]*{_LINE_BREAK}[ \t]*(?=(\w))")
_LETTER_HYPHEN_LETTER = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")
_WHITESPACE = re.compile(r"\s+")

# Before NFKC: Arabic presentation-form diacritics are deleted. A superscript/subscript digit run
# is a power after a digit or a unit (10^5, m^3) and a footnote marker elsewhere (deleted); NFKC
# would otherwise turn it into plain digits.
_PRE_NFKC_DELETE = re.compile("[ﹰ-ﹿﱞ-ﱣ]")
_SCRIPT_DIGITS: Final = "²³¹⁰⁴-⁹₀-₉"
_SCRIPT_RUN = re.compile(
    rf"(?:(?<![^\W\d_])(?P<unit>cm|mm|km|kg|ft|yd|m/s|m)|(?P<digit>\d))?(?P<run>[{_SCRIPT_DIGITS}]+)",
    re.IGNORECASE,
)
_ZERO_WIDTH_SPACE: Final = "​"
# Other zero-width and bidi control characters that PDF text extraction scatters through text.
_INVISIBLE = re.compile("[‌-‏‪-‮⁠-⁤⁦-⁩﻿]")
# Arabic diacritics (U+064B-U+065F, U+0670) and tatweel (U+0640).
_ARABIC_MARKS = re.compile("[ً-ٰٟـ]")

_CHAR_MAP: Final[dict[int | str, str | None]] = {
    # Apostrophes and single quotes -> plain apostrophe (possessives survive)
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "′": "'",
    # Double quotes: deleted
    '"': None,
    "“": None,
    "”": None,
    "„": None,
    "‟": None,
    "″": None,
    "«": None,
    "»": None,
    # Dashes -> hyphen-minus
    "‐": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "―": "-",
    "−": "-",
    # Arabic punctuation -> Latin
    "،": ",",
    "؛": ";",
    "؟": "?",
    "٪": "%",
    "٫": ".",
    "٬": ",",
    # Arabic letter variants
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ٱ": "ا",
    "ى": "ي",
    "ة": "ه",
    "ؤ": "ء",  # hamza on waw and on yaa both read as the bare hamza
    "ئ": "ء",
    # Arabic-Indic and Eastern Arabic digits -> ASCII
    **{0x0660 + i: str(i) for i in range(10)},
    **{0x06F0 + i: str(i) for i in range(10)},
}
_TRANSLATE: Final = str.maketrans(_CHAR_MAP)


def _script_digits(match: re.Match[str]) -> str:
    """A super/subscript digit run after a digit or unit is a power; elsewhere a footnote marker."""
    before = match.group("digit") or match.group("unit")
    if before is None:
        return ""
    return before + "^" + "".join(str(unicodedata.digit(c)) for c in match.group("run"))


def _join_break(match: re.Match[str]) -> str:
    left, right = match.group(1), match.group(2)
    return left if _LETTER.fullmatch(left) and _LETTER.fullmatch(right) else f"{left}-"


def normalise(text: str) -> str:
    """Reduce text to a form in which formatting differences vanish. Idempotent.

    Steps, in order:
    1. delete Arabic presentation diacritics; a super/subscript digit run after a digit or a
       unit (m, cm, mm, km, ft, yd, m/s, kg) becomes "^" and the digits (a power), anywhere
       else it is deleted (a footnote marker); all before NFKC, which would otherwise turn them
       into letters and digits;
    2. NFKC; zero-width space becomes a space, other invisible/bidi controls are deleted;
    3. case-fold, then NFKC again (case-folding can leave non-NFKC text);
    4. delete Arabic diacritics and tatweel;
    5. join a word or number hyphenated at a line break (needs the line break, so before
       whitespace collapse, and before en/em dashes are mapped: only a real hyphen hyphenates);
    6. delete the remaining soft hyphens; map quotes, dashes, Arabic letters, digits and
       punctuation (double quotes are deleted, apostrophes kept);
    7. delete a hyphen between two letters (so "well-known", "wellknown" and a line-broken
       "well-" "known" agree; never between digits);
    8. collapse whitespace and trim.
    """
    text = _SCRIPT_RUN.sub(_script_digits, _PRE_NFKC_DELETE.sub("", text))
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text.replace(_ZERO_WIDTH_SPACE, " "))
    text = unicodedata.normalize("NFKC", text.casefold())
    text = _ARABIC_MARKS.sub("", text)
    text = _HYPHEN_AT_BREAK.sub(_join_break, text)
    text = text.replace("­", "").translate(_TRANSLATE)
    text = _LETTER_HYPHEN_LETTER.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


# A page ends in a word or number broken for the next page: a letter or digit and a hyphen (after
# a letter also U+2011; after a digit also the dashes ranges are set with).
_BREAKS_A_WORD = re.compile(r"(?:\d[\-‐-―−­]|[^\W\d_][\-‐‑­]|_[\-‐­])\Z")
_STARTS_WORD = re.compile(r"\w")
_NEXT_CONTINUES_NUMBER = re.compile(r"(?:[\-‐-―−]|[.,])\d")
_PREV_ENDS_NUMBER_PART = re.compile(r"\d[.,/]\Z")


def _trim(needle: str) -> str:
    """Trim quote marks, sentence punctuation, brackets, bullets and a leading list dash."""
    while True:
        trimmed = needle.strip(_QUOTE_TRIM)
        if trimmed.startswith("-") and trimmed[1:2].isspace():  # a list dash, not a minus sign
            trimmed = trimmed[1:]
        if trimmed == needle:
            return needle
        needle = trimmed


def _pattern(needle: str) -> re.Pattern[str]:
    """The needle, which must not be glued to more of the same word or number.

    A needle starting with a digit (or a minus sign and a digit) must not follow a word
    character, a hyphen, a power sign or ``%``, nor be the tail of a number (``1,000,000``,
    ``1.5``, ``1:2``, ``10×20``, ``1 000``). One ending with a digit must not be followed by a
    word character, ``%``, a power sign, or the start of a longer number (``10.5``, ``5-10``,
    ``10:30``, ``10×20``, ``1 000``). One ending with ``%`` must not run into ``-15%``.
    """
    first_digit = needle[0].isdigit() or (needle[0] == "-" and needle[1:2].isdigit())
    start = r"(?<!\w)"
    if first_digit:
        start = r"(?<![\w^%-])(?<!\d[.,/:×])"
        if re.match(r"\d{3}(?!\d)", needle):
            start += r"(?<!\d )"
    end = r"(?!\w)"
    if needle[-1].isdigit():
        end = r"(?![\w%^])(?![.,/:\-]\d)(?!×\d)(?! \d{3}(?!\d))"
    elif needle[-1] == "%":
        end = r"(?!\w)(?!-\d)"
    return re.compile(start + re.escape(needle) + end)


def _edge_refused(
    pages: list[str], first: int, second: int, needle: str, at_start: bool, at_end: bool
) -> bool:
    """A match at the edge of a window of pages ``first..second`` that continues over the edge.

    The previous page ends in a hyphenated word (or number part) that this window's first page
    finishes, or the window's last page ends in one that the next page finishes. Only the raw
    text at the neighbouring page's edge is read, with invisible characters deleted first; a
    page that is empty or whitespace only is skipped for the nearest one beyond it.
    """
    if at_start:
        previous = _neighbour(pages, range(first - 2, -1, -1)).rstrip()
        if _BREAKS_A_WORD.search(previous):
            return True
        if needle[0].isdigit() and _PREV_ENDS_NUMBER_PART.search(previous):
            return True
    if at_end:
        following = _neighbour(pages, range(second, len(pages))).lstrip()
        last = _visible(pages[second - 1]).rstrip()
        if _BREAKS_A_WORD.search(last) and _STARTS_WORD.match(following):
            return True
        if needle[-1].isdigit() and _NEXT_CONTINUES_NUMBER.match(following):
            return True
    return False


def _visible(text: str) -> str:
    """Raw page text without zero-width, bidi and BOM characters (which ``strip`` keeps)."""
    return _INVISIBLE.sub("", text.replace(_ZERO_WIDTH_SPACE, ""))


def _neighbour(pages: list[str], indexes: range) -> str:
    """The first page (0-based ``indexes``, in order) with visible text, or ``""``: glue is
    looked for on the nearest non-empty page in that direction."""
    for index in indexes:
        text = _visible(pages[index])
        if text.strip():
            return text
    return ""


def find_quote(quote: str, pages: list[str], page: int) -> tuple[int, int] | None:
    """Where the quote is in the document, as 1-based ``(start_page, end_page)``, or ``None``.

    ``page`` is the page the model cited (1-based). Searched in order: that page, the page
    before, the page after, then that page joined to the next, then the previous page joined
    to it (the raw texts joined by a line break, then normalised, so a word hyphenated across
    the break rejoins). The match must not be glued to a word character on either side, nor
    continue a word or number over a page break at the edge of the pages searched. In a joined
    search only a match that crosses from one page into the next counts.
    """
    if not 1 <= page <= len(pages):
        return None
    needle = _trim(normalise(quote))
    if not MIN_QUOTE_CHARS <= len(needle) <= MAX_QUOTE_CHARS:
        return None
    pattern = _pattern(needle)

    cache: dict[int, str] = {}

    def single(number: int) -> str | None:
        if not 1 <= number <= len(pages):
            return None
        if number not in cache:
            cache[number] = normalise(pages[number - 1])
        return cache[number]

    def found_alone(number: int) -> bool:
        text = single(number)
        if text is None:
            return False
        for match in pattern.finditer(text):
            at_start = match.start() == 0
            at_end = text[match.end() :] in ("", "-")
            if not _edge_refused(pages, number, number, needle, at_start, at_end):
                return True
        return False

    def found_joined(first: int, second: int) -> bool:
        head, tail = single(first), single(second)
        if head is None or tail is None:
            return False
        joined = normalise(pages[first - 1].rstrip() + "\n" + pages[second - 1].lstrip())
        head_end = len(head) - (1 if head.endswith("-") else 0)
        tail_start = len(joined) - len(tail)
        for match in pattern.finditer(joined):
            if match.end() <= head_end or match.start() >= tail_start:
                continue  # wholly inside one page: only the single-page search may accept it
            at_start = match.start() == 0
            at_end = joined[match.end() :] in ("", "-")
            if not _edge_refused(pages, first, second, needle, at_start, at_end):
                return True
        return False

    for number in (page, page - 1, page + 1):
        if found_alone(number):
            return (number, number)
    for first, second in ((page, page + 1), (page - 1, page)):
        if first >= 1 and second <= len(pages) and found_joined(first, second):
            return (first, second)
    return None
