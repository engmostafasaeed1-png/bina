"""Figure checks: the sentences of an answer with a number the tool results do not back."""

import re
from typing import Any, Final

from app.tenders.figures import DIGITS, Backing, figure_list

__all__ = ["Backing", "check_figures"]

_LIST_MARKER: Final = re.compile(r"^(\s*(?:[-*•]\s*)?\d+[.)])\s+")
_SENTENCE_END: Final = re.compile(r"(?<=[.!?؟])\s+")


def _figures(sentence: str, id_pattern: re.Pattern[str]) -> list[str]:
    return figure_list(id_pattern.sub(" ", sentence.translate(DIGITS)))


def check_figures(text: str, backing: Backing, id_pattern: re.Pattern[str]) -> list[dict[str, Any]]:
    """The sentences of ``text`` with a figure that ``backing`` does not back: each with its
    span in ``text`` (``start``, ``end``), the sentence and the unbacked figures. List markers
    and what ``id_pattern`` matches (ids) are not figures."""
    flags: list[dict[str, Any]] = []
    offset = 0
    for line in text.split("\n"):
        marker = _LIST_MARKER.match(line)
        marked = 0 if marker is None else len(marker.group(1))  # a marker ends no sentence
        ends = [m.end() for m in _SENTENCE_END.finditer(line) if m.start() > marked]
        cuts = [0, *ends, len(line)]
        for n, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False)):
            sentence = line[a:b]
            body = sentence if n > 0 else " " * marked + sentence[marked:]
            unbacked = [f for f in _figures(body, id_pattern) if not backing.backs(f)]
            if unbacked:
                stripped = sentence.strip()
                start = offset + a + (len(sentence) - len(sentence.lstrip()))
                flags.append(
                    {
                        "start": start,
                        "end": start + len(stripped),
                        "sentence": stripped,
                        "figures": list(dict.fromkeys(unbacked)),
                    }
                )
        offset += len(line) + 1
    return flags
