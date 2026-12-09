"""Tool results: a JSON head and one block of untrusted text, trimmed to a limit."""

from collections.abc import Sequence


class ToolError(Exception):
    """A tool call that cannot be answered: ``code`` for the program, ``message`` for the model."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


def clean(text: str | None, *, block_open: str, block_close: str) -> str:
    """One line, without the block delimiters."""
    if not text:
        return ""
    text = " ".join(text.split())
    while block_open in text or block_close in text:
        text = " ".join(text.replace(block_open, "").replace(block_close, "").split())
    return text


def _join(head: str, lines: Sequence[str], block_open: str, block_close: str) -> str:
    if not lines:
        return head
    return "\n".join([head, block_open, *lines, block_close])


def fit(head: str, lines: Sequence[str], limit: int, *, block_open: str, block_close: str) -> str:
    """``head`` (the JSON) and the text block of ``lines``, at most ``limit`` characters. The
    block keeps its closing line; when something is cut, a trimmed note says so. The block gets
    at least half the room when the JSON is long."""
    trimmed = f"[trimmed to {limit} characters]"
    full = _join(head, lines, block_open, block_close)
    if len(full) <= limit:
        return full
    block = ""
    if lines:
        fixed = len(block_open) + len(block_close) + 1
        share = max(limit // 2, limit - len(head) - len(trimmed) - 2)
        room = share - fixed - (len(trimmed) + 1)  # the sum of (line + newline) kept
        kept: list[str] = []
        used = 0
        cut = False
        for line in lines:
            if used + len(line) + 1 <= room:
                kept.append(line)
                used += len(line) + 1
                continue
            left = room - used - 1
            if left > 0:
                kept.append(line[:left])
            cut = True
            break
        if cut:
            kept.append(trimmed)
        block = "\n".join([block_open, *kept, block_close])
    head_room = limit - (len(block) + 1 if block else 0)
    if len(head) > head_room:
        head = head[: max(head_room - len(trimmed) - 1, 0)] + "\n" + trimmed
    return f"{head}\n{block}" if block else head
