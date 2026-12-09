"""PDF page text."""

import io
import logging

from pypdf import PdfReader

logger = logging.getLogger(__name__)

_MIN_TEXT_CHARS = 20  # as in app.ai.pagetext: fewer non-space characters is no text


def parse_pages(data: bytes, upto: int) -> tuple[list[str], int]:
    """The text of the PDF's first ``upto`` pages (as ``app.ai.pagetext.page_texts``: ``""``
    for a page without text) and its page count; ``([], 0)`` when it cannot be read."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            return [], 0
        total = len(reader.pages)
    except Exception:  # untrusted input: any parser failure means unreadable
        return [], 0
    texts: list[str] = []
    for index in range(min(upto, total)):
        try:
            text = reader.pages[index].extract_text() or ""
        except Exception as exc:  # one bad page must not lose the rest
            logger.warning("page text extraction failed: %s", type(exc).__name__)
            text = ""
        texts.append(text if len("".join(text.split())) >= _MIN_TEXT_CHARS else "")
    return texts, total
