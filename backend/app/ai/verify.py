"""Check that a quote an AI model gave really appears in the document, near the cited page.

Matching is exact substring matching on normalised text. Normalising only absorbs differences
of typography (case, spacing, quote and dash styles, line-break hyphens) and of Arabic spelling
variants and digit style; it never ignores or reorders words.
"""

import re
import unicodedata
from typing import Final

MIN_QUOTE_CHARS: Final = 20

_QUOTE_MARKS: Final = "\"'"
_HYPHENS: Final = "-‐­"  # hyphen-minus, hyphen (U+2011 becomes this under NFKC), soft hyphen
_LINE_BREAK: Final = r"(?:\r\n|[\n\r  \x0b\x0c])"

# Hyphen directly after a letter or digit, a single line break, then a letter or digit.
_HYPHEN_AT_BREAK = re.compile(rf"(?<=\w)[{_HYPHENS}][ \t]*{_LINE_BREAK}[ \t]*(?=\w)")
_WHITESPACE = re.compile(r"\s+")
# Zero-width and bidi control characters that PDF text extraction scatters through Arabic text.
_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿]")

_CHAR_MAP: Final[dict[int | str, str]] = {
    # Curly and typographic quotes -> plain
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "′": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "‟": '"',
    "″": '"',
    "«": '"',
    "»": '"',
    # Dashes -> hyphen-minus
    "‐": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "―": "-",
    "−": "-",
    # Arabic letter variants
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ٱ": "ا",
    "ى": "ي",
    "ة": "ه",
    # Arabic-Indic and Eastern Arabic digits -> ASCII
    **{0x0660 + i: str(i) for i in range(10)},
    **{0x06F0 + i: str(i) for i in range(10)},
}
_TRANSLATE: Final = str.maketrans(_CHAR_MAP)
# Arabic diacritics (U+064B-U+0652, U+0670) and tatweel (U+0640): removed.
_ARABIC_MARKS = re.compile("[ً-ْٰـ]")


def normalise(text: str) -> str:
    """Reduce text to a form in which formatting differences vanish. Idempotent.

    Order matters: NFKC and case-folding first so the later character maps see canonical forms;
    Arabic marks, letters and digits next; the hyphen-at-line-break join before whitespace is
    collapsed (it needs the line break) and before dashes are mapped (only a real hyphen, not an
    en or em dash, is a hyphenation); whitespace last so everything above leaves it tidy.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    text = unicodedata.normalize("NFKC", text.casefold())
    text = _ARABIC_MARKS.sub("", text)
    text = _HYPHEN_AT_BREAK.sub("", text)
    text = text.replace("­", "")  # a soft hyphen not at a line break is invisible
    text = text.translate(_TRANSLATE)
    return _WHITESPACE.sub(" ", text).strip()


def find_quote(quote: str, pages: list[str], page: int) -> tuple[int, int] | None:
    """Where the quote is in the document, as 1-based ``(start_page, end_page)``, or ``None``.

    ``page`` is the page the model cited (1-based). Searched in order: that page, the page
    before, the page after, then that page joined to the next, then the previous page joined
    to it. Only the neighbouring pages are normalised, never the whole document.
    """
    if not 1 <= page <= len(pages):
        return None
    needle = normalise(quote).strip(_QUOTE_MARKS + " ")  # the model may wrap the quote in quotes
    if len(needle) < MIN_QUOTE_CHARS:
        return None

    cache: dict[int, str] = {}

    def text_of(number: int) -> str | None:
        if not 1 <= number <= len(pages):
            return None
        if number not in cache:
            cache[number] = normalise(pages[number - 1])
        return cache[number]

    for number in (page, page - 1, page + 1):
        text = text_of(number)
        if text is not None and needle in text:
            return (number, number)
    for first, second in ((page, page + 1), (page - 1, page)):
        a, b = text_of(first), text_of(second)
        if a is not None and b is not None and needle in f"{a} {b}":
            return (first, second)
    return None
