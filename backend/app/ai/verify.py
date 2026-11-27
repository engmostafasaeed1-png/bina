"""Check that a quote an AI model gave really appears in the document, near the cited page.

Matching is exact, word-bounded substring matching on normalised text. Normalising only absorbs
differences of typography (case, spacing, quote, dash and hyphenation styles, trailing
punctuation) and of Arabic spelling variants, diacritics and digit style; it never ignores or
reorders words, and the match must start and end on a word boundary.
"""

import re
import unicodedata
from typing import Final

MIN_QUOTE_CHARS: Final = 20

# Trimmed from both ends of a normalised quote: the quote marks and sentence punctuation a model
# adds around what it copies. The 20-character minimum is checked after this.
_QUOTE_TRIM: Final = " \t\n'\".,;:"

_HYPHENS: Final = "-‐­"  # hyphen-minus, hyphen (U+2011 becomes this), soft hyphen
_LINE_BREAK: Final = r"(?:\r\n|[\n\r  \x0b\x0c])"
_LETTER = re.compile(r"[^\W\d_]")

# A word or number broken at a line end: a letter on each side loses hyphen and break; any other
# pair (digits, a digit and a letter) keeps the hyphen and loses only the break.
_HYPHEN_AT_BREAK = re.compile(rf"(\w)[{_HYPHENS}][ \t]*{_LINE_BREAK}[ \t]*(?=(\w))")
_LETTER_HYPHEN_LETTER = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")
_WHITESPACE = re.compile(r"\s+")

# Before NFKC: Arabic presentation-form diacritics, and superscript/subscript digits (which NFKC
# would turn into plain digits, so a footnote marker "1" would become part of the text).
_PRE_NFKC_DELETE = re.compile("[ﹰ-ﹿﱞ-ﱣ²³¹⁰⁴-⁹₀-₉]")
_ZERO_WIDTH_SPACE = "​"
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


def _join_break(match: re.Match[str]) -> str:
    left, right = match.group(1), match.group(2)
    return left if _LETTER.fullmatch(left) and _LETTER.fullmatch(right) else f"{left}-"


def normalise(text: str) -> str:
    """Reduce text to a form in which formatting differences vanish. Idempotent.

    Steps, in order:
    1. delete Arabic presentation diacritics and super/subscript digits (before NFKC, which
       would otherwise turn them into letters and digits);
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
    text = _PRE_NFKC_DELETE.sub("", text)
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text.replace(_ZERO_WIDTH_SPACE, " "))
    text = unicodedata.normalize("NFKC", text.casefold())
    text = _ARABIC_MARKS.sub("", text)
    text = _HYPHEN_AT_BREAK.sub(_join_break, text)
    text = text.replace("­", "").translate(_TRANSLATE)
    text = _LETTER_HYPHEN_LETTER.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


def find_quote(quote: str, pages: list[str], page: int) -> tuple[int, int] | None:
    """Where the quote is in the document, as 1-based ``(start_page, end_page)``, or ``None``.

    ``page`` is the page the model cited (1-based). Searched in order: that page, the page
    before, the page after, then that page joined to the next, then the previous page joined
    to it (the raw texts joined by a line break, then normalised, so a word hyphenated across
    the break rejoins). The match must not be glued to a word character on either side.
    """
    if not 1 <= page <= len(pages):
        return None
    needle = normalise(quote).strip(_QUOTE_TRIM)  # the model may wrap or end it with punctuation
    if len(needle) < MIN_QUOTE_CHARS:
        return None
    pattern = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)")

    cache: dict[int, str] = {}

    def single(number: int) -> str | None:
        if not 1 <= number <= len(pages):
            return None
        if number not in cache:
            cache[number] = normalise(pages[number - 1])
        return cache[number]

    for number in (page, page - 1, page + 1):
        text = single(number)
        if text is not None and pattern.search(text):
            return (number, number)
    for first, second in ((page, page + 1), (page - 1, page)):
        if first < 1 or second > len(pages):
            continue
        joined = normalise(pages[first - 1].rstrip() + "\n" + pages[second - 1].lstrip())
        if pattern.search(joined):
            return (first, second)
    return None
