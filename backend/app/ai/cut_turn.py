"""The estimated token use of a converse turn that was cut short.

A turn that times out, whose connection drops, or that the caller stops reading ends without the
provider's own token counts, yet the provider may have billed it: the request had been sent, and
some answer may have been written. Recording it as zero tokens would undercount both the turn's
cost and ``ai_usage`` (and so the monthly cap). The estimate errs high, like the cap:

- input: every character of the request (system prompt, messages, tool calls and results, tool
  definitions) at ``CHARS_PER_TOKEN``, plus ``TOKENS_PER_PAGE`` for each page of the PDFs sent;
- output: the answer text received before the cut, at the same rate.

Only a turn that reached the provider is estimated this way; one refused before any call
(switch, cap, an unusable provider) records nothing, as before.
"""

import io
import json
import logging
import math
from typing import Final

from pypdf import PdfReader

from app.ai.types import ConverseRequest

logger = logging.getLogger(__name__)

# A cautious rate: most text is 3-4 characters per token (as ``openai_backend.CHARS_PER_TOKEN``).
CHARS_PER_TOKEN: Final = 3
# The same page allowance as the tender estimate (``app.tenders.estimate.TOKENS_PER_PAGE``).
TOKENS_PER_PAGE: Final = 1_600


def _pages(pdf_bytes: bytes) -> int:
    try:
        return max(1, len(PdfReader(io.BytesIO(pdf_bytes), strict=False).pages))
    except Exception as exc:  # an unreadable file still went to the model: count one page
        logger.debug("Could not count the pages of a PDF: %s", type(exc).__name__)
        return 1


def request_chars(req: ConverseRequest) -> int:
    """The characters of everything the request sends, documents aside."""
    chars = len(req.system)
    for message in req.messages:
        chars += len(message.text)
        for call in message.tool_calls:
            chars += len(call.name) + len(json.dumps(call.input, ensure_ascii=False))
        for result in message.tool_results:
            chars += len(result.content)
    for tool in req.tools:
        chars += len(tool.name) + len(tool.description)
        chars += len(json.dumps(tool.input_schema, ensure_ascii=False))
    return chars


def cut_turn_tokens(req: ConverseRequest, answered_chars: int) -> tuple[int, int]:
    """The (input, output) tokens to record for a turn cut short after ``answered_chars``
    characters of answer text."""
    tokens_in = math.ceil(request_chars(req) / CHARS_PER_TOKEN)
    tokens_in += sum(_pages(d.pdf_bytes) for d in req.documents) * TOKENS_PER_PAGE
    return tokens_in, math.ceil(answered_chars / CHARS_PER_TOKEN)
