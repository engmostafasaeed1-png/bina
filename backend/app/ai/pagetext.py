"""Text of each page of a PDF, for checking that a quoted passage really is in the contract.

Known limit: some PDFs (older Arabic documents, scanned-then-OCRed ones, some exports) yield
Arabic text in visual, reversed order. Such text cannot be verified against a quote in reading
order, so every quote for such a document fails the check. PDFs made with a shaping engine and
a modern font (as in the tests) extract in reading order.
"""

import io
import logging

from pypdf import PdfReader

logger = logging.getLogger(__name__)

# Same threshold as document intake: a page with fewer non-space characters has no text layer.
_MIN_TEXT_CHARS = 20


def page_texts(pdf_bytes: bytes) -> list[str]:
    """One string per page; ``""`` for a page without text. ``[]`` for a PDF that cannot be read."""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        if reader.is_encrypted and not reader.decrypt(""):  # many PDFs open with no password
            return []
        pages = list(reader.pages)
    except Exception:  # untrusted input: any parser failure (corrupt, encrypted) means unusable
        return []
    texts: list[str] = []
    for page in pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # one bad page must not lose the rest; it counts as no text
            # The type only: the exception's message could quote the page.
            logger.warning("page text extraction failed: %s", type(exc).__name__)
            text = ""
        texts.append(text if len("".join(text.split())) >= _MIN_TEXT_CHARS else "")
    return texts


def all_pages_have_text(pages: list[str]) -> bool:
    """False when there are no pages or any page is blank after stripping."""
    return bool(pages) and all(page.strip() for page in pages)
