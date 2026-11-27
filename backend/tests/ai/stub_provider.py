"""A stand-in OpenAI-compatible provider for tests: canned replies, every request recorded.

No network: the backend is given ``StubProvider.transport()``, an ``httpx.MockTransport``.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx

_DEFAULT_USAGE: dict[str, Any] = {"prompt_tokens": 120, "completion_tokens": 30}

Reply = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


def chat(
    content: str | None,
    *,
    finish_reason: str | None = "stop",
    model: Any = "stub-model-1",
    usage: dict[str, Any] | None = _DEFAULT_USAGE,
) -> httpx.Response:
    """A 200 chat completion with one choice whose message holds ``content``."""
    body: dict[str, Any] = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
    }
    if model is not None:
        body["model"] = model
    if usage is not None:
        body["usage"] = usage
    return httpx.Response(200, json=body)


def status(code: int, body: str = "", headers: dict[str, str] | None = None) -> httpx.Response:
    """A reply with only a status, a raw body and headers."""
    return httpx.Response(code, content=body.encode(), headers=headers)


class StubProvider:
    """Answers each request with the next reply (the last one repeats) and records it."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies) or [chat("ok")]
        self.requests: list[httpx.Request] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        index = min(len(self.requests), len(self.replies)) - 1
        reply = self.replies[index]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return reply(request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]

    def system_text(self, n: int = -1) -> str:
        text: str = self.bodies()[n]["messages"][0]["content"]
        return text

    def user_text(self, n: int = -1) -> str:
        text: str = self.bodies()[n]["messages"][1]["content"]
        return text
