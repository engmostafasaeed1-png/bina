"""Server-sent events for an agent turn: framing and the polling stream."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol

from fastapi import Request

EVENTS_PER_POLL = 500
CLOSING_EVENTS = ("done", "error")


class Ev(Protocol):
    """A stored event: its sequence number, type and JSON data."""

    @property
    def seq(self) -> int: ...

    @property
    def type(self) -> str: ...

    @property
    def data(self) -> dict[str, Any]: ...


def frame(seq: int | None, kind: str, data: dict[str, Any]) -> str:
    head = "" if seq is None else f"id: {seq}\n"
    return f"{head}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def event_stream(
    request: Request,
    poll: Callable[[int], Awaitable[tuple[list[Ev], bool, bool]]],
    after: int,
    *,
    interrupted_code: str,
    poll_seconds: float,
    heartbeat_seconds: float,
    stream_seconds: float,
) -> AsyncIterator[str]:
    """The events ``poll(after)`` gives, as frames, until ``done`` or ``error``, until the turn
    is over (``poll`` says whether it is, and whether it died: then a closing ``error`` with
    ``interrupted_code`` is sent), when the browser goes, or after ``stream_seconds``."""
    started = beat = time.monotonic()
    while True:
        if await request.is_disconnected():
            return
        events, over, died = await poll(after)
        for event in events:
            yield frame(event.seq, event.type, event.data)
            after = event.seq
            if event.type in CLOSING_EVENTS:
                return
        if over and len(events) < EVENTS_PER_POLL:
            if died:  # the reaper ended the job: nothing else will close the stream
                yield frame(None, "error", {"code": interrupted_code, "incomplete": after > 0})
            return
        now = time.monotonic()
        if now - started >= stream_seconds:
            return
        if now - beat >= heartbeat_seconds:
            beat = now
            yield ": keep-alive\n\n"
        await asyncio.sleep(poll_seconds)
