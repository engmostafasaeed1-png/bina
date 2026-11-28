"""Gateway ``match()``: the Claude backend's request, parsing and error mapping, and the fake."""

from typing import Any

import anthropic
import httpx2
import pytest

from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.types import MatchedPair, MatchItem, MatchRequest, MatchResult
from tests.ai.test_extract import _message, _status_error, _StubClient, _text


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> type[_StubClient]:
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _StubClient)
    return _StubClient


def _request(max_pairs: int = 200) -> MatchRequest:
    return MatchRequest(
        task="pmo_link_match",
        left=[MatchItem("A-100", "A-100 — Pour slab\nlevel 3"), MatchItem("A-200", "A-200 — Roof")],
        right=[MatchItem("e-1", "CE-9 — Concrete works"), MatchItem("e-2", "CE-7 — Roofing")],
        instructions="Match schedule to cost.",
        max_pairs=max_pairs,
    )


def _record(left: str, right: str, confidence: str = "high", reason: str = "Same work.") -> str:
    return (
        f"@@record\nleft: {left}\nright: {right}\nconfidence: {confidence}\n"
        f"reason: {reason}\n@@end\n"
    )


async def test_match_parses_pairs_and_maps_aliases(stub: type[_StubClient]) -> None:
    stub.message = _message(
        [
            _text("Here are the pairs.\n" + _record("L1", "R1", "high", "Slab is concrete.")),
            _text(_record("l2", "r2", "Medium", "Roof and roofing.")),
        ]
    )
    result = await ClaudeBackend(api_key="k").match(_request())
    assert (result.status, result.model, result.input_tokens, result.output_tokens) == (
        "done",
        "claude-opus-5-5",
        11,
        7,
    )
    assert result.pairs == [
        MatchedPair("A-100", "e-1", "high", "Slab is concrete."),
        MatchedPair("A-200", "e-2", "medium", "Roof and roofing."),
    ]
    kw = stub.last_kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["max_tokens"] == 64000
    assert kw["output_config"] == {"effort": "high"}
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["fallbacks"] == "default"
    assert kw["system"] == "Match schedule to cost."
    for banned in ("thinking", "temperature", "top_p", "top_k"):
        assert banned not in kw
    (block,) = kw["messages"][0]["content"]  # text only: no document, no citations
    assert block["type"] == "text"
    sent = block["text"]
    assert "L1: A-100 — Pour slab level 3" in sent  # one line per item
    assert "L2: A-200 — Roof" in sent
    assert "R1: CE-9 — Concrete works" in sent
    assert "R2: CE-7 — Roofing" in sent
    assert "e-1" not in sent and "pmo_link_match" not in sent  # keys and task are never sent
    assert "@@record" in sent


async def test_unknown_alias_and_duplicate_dropped(stub: type[_StubClient]) -> None:
    stub.message = _message(
        [
            _text(
                _record("L1", "R1")
                + _record("L1", "R1", "low", "Again.")  # repeated pair
                + _record("L3", "R1")  # no such left item
                + _record("L1", "R9")  # no such right item
                + _record("A-100", "e-2")  # a key, not an alias
                + _record("L2", "R1", "certain")  # not a confidence
                + "@@record\nleft: L2\nconfidence: low\n@@end\n"  # no right
                + _record("L2", "R2", "low", "")
            )
        ]
    )
    result = await ClaudeBackend(api_key="k").match(_request())
    assert result.status == "done"
    assert result.pairs == [
        MatchedPair("A-100", "e-1", "high", "Same work."),
        MatchedPair("A-200", "e-2", "low", ""),
    ]


async def test_max_pairs_keeps_the_first_records(stub: type[_StubClient]) -> None:
    stub.message = _message([_text(_record("L1", "R1") + _record("L2", "R2"))])
    result = await ClaudeBackend(api_key="k").match(_request(max_pairs=1))
    assert [(p.left_key, p.right_key) for p in result.pairs] == [("A-100", "e-1")]


@pytest.mark.parametrize(
    ("message", "status", "code"),
    [
        (_status_error(400), "error", "document_too_large"),
        (_status_error(503), "error", "ai_unavailable"),
        (
            anthropic.APIConnectionError(
                request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
            ),
            "error",
            "ai_unavailable",
        ),
        (_message([_text(_record("L1", "R1"))], "max_tokens"), "error", "answer_cut_off"),
        (_message([_text(_record("L1", "R1"))], "refusal"), "refused", None),
    ],
)
async def test_match_error_mapping(
    stub: type[_StubClient], message: Any, status: str, code: str | None
) -> None:
    stub.message = message
    result = await ClaudeBackend(api_key="k").match(_request())
    assert (result.status, result.error_code, result.pairs) == (status, code, [])
    assert result.model == "claude-opus-5-5"


async def test_fake_match_script() -> None:
    scripted = MatchResult("done", [MatchedPair("A-100", "e-1", "low", "r")], "fake", 1, 2)
    backend = FakeBackend(match_script={"pmo_link_match": scripted})
    assert await backend.match(_request()) is scripted
    other = MatchRequest("other", [], [], "x")
    default = await backend.match(other)
    assert (default.status, default.pairs, default.model) == ("done", [], "fake")
    assert backend.match_requests == [_request(), other]
