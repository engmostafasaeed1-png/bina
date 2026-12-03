"""The scripted demo backend: answers from the pack's truth, through the product's own mapping."""

import json
import re
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.ai.pricing import claude_default_prices
from app.ai.types import (
    AskRequest,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    ExtractRequest,
    MatchItem,
    MatchRequest,
    SourceDocument,
    TextDelta,
    ToolCallEvent,
    ToolResult,
    TurnEnd,
)
from app.demo.pack import (
    CONTRACTOR,
    DEVELOPER,
    EMPTY_TRUTH,
    LINK_PAIRS,
    TENDER_FRONT,
    build_demo_truth,
)
from app.demo.scripted import (
    COST,
    DEFAULT_ANSWER,
    DELAY,
    MODEL,
    NOTICE,
    ScriptedDemoBackend,
    demo_backend,
    topic_of,
)
from app.notices import letters, register
from app.notices.drafting import TASK as DRAFT_TASK
from app.notices.prompts import draft_instructions
from app.notices.sides import owed_by_for
from app.pmo.links import element_text
from app.pmo.prompts import LINK_MATCH_INSTRUCTIONS, LINK_MATCH_TASK
from app.projects.models import ContractRole
from app.tenders.prompts import ANSWER_LANGUAGE_LINE

TODAY = date(2026, 11, 26)
TRUTH = build_demo_truth(TODAY)


def _doc(title: str) -> SourceDocument:
    return SourceDocument(uuid.uuid4(), title, b"%PDF-1.4 demo")


def _register_input(role: ContractRole) -> register.RegisterInput:
    return register.RegisterInput(
        contract_id=uuid.uuid4(),
        form="fidic_2017_red",
        governing_law="SA",
        sources=[
            register.RegisterSource(uuid.uuid4(), "Particular Conditions", "particular_conditions"),
            register.RegisterSource(uuid.uuid4(), "General Conditions", "general_conditions"),
        ],
        gc_missing=False,
        role=role,
    )


@pytest.mark.parametrize(("project", "role"), [(CONTRACTOR, "contractor"), (DEVELOPER, "employer")])
async def test_scripted_register_matches_truth(project: str, role: ContractRole) -> None:
    loaded = _register_input(role)
    docs = [SourceDocument(s.document_id, s.title, b"%PDF-") for s in loaded.sources]
    result = await ScriptedDemoBackend(TRUTH).extract(register.build_request(loaded, docs))

    mapped = register.map_result(uuid.uuid4(), uuid.uuid4(), loaded, result)

    truth = TRUTH.duties[project]  # type: ignore[index]
    assert (mapped.uncited, mapped.invalid, mapped.unstated_party) == (0, 0, 0)
    assert len(result.records) == len(truth)
    assert {(d.clause_ref, d.kind, d.owing_party) for d in mapped.duties} == {
        (d.clause_ref, d.kind, d.owing_party) for d in truth
    }
    assert all(c["start_page"] == 1 for d in mapped.duties for c in d.citations)
    if project == DEVELOPER:  # an "either" duty is split into ours and theirs (Plan 04b)
        sides = {d.owed_by for d in mapped.duties if d.clause_ref == "20.2.1"}
        assert sides == {"us", "other_side"}
    else:
        assert {d.owed_by for d in mapped.duties} == {"us", "other_side"}  # 20.2.2 the Engineer's


def _letter_input(
    title: str, role: ContractRole, duties: list[letters.LetterDuty]
) -> letters.LetterInput:
    return letters.LetterInput(uuid.uuid4(), uuid.uuid4(), title, "key", duties, role)


async def test_scripted_letter_events_by_mail_number() -> None:
    backend = ScriptedDemoBackend(TRUTH)
    for number, events in TRUTH.letter_events.items():
        developer = not number.startswith("C2-")
        role: ContractRole = "employer" if developer else "contractor"
        project = DEVELOPER if developer else CONTRACTOR
        duties = [
            letters.LetterDuty(uuid.uuid4(), d.clause_ref, d.title, d.kind, d.trigger, None, side)
            for d in TRUTH.duties[project]
            for side in (
                ("us", "other_side")
                if d.owing_party == "either" and d.kind in register.SPLIT_EITHER_KINDS
                else (owed_by_for(role, d.owing_party),)  # type: ignore[arg-type]
            )
        ]
        loaded = _letter_input(f"{number} Some subject", role, duties)
        result = await backend.extract(letters.build_request(loaded, b"%PDF-"))
        mapped = letters.map_result(uuid.uuid4(), uuid.uuid4(), loaded, result)
        assert (mapped.uncited, mapped.invalid) == (0, 0)
        assert [(e.kind, e.event_date) for e in mapped.events] == [
            (e.kind, e.event_date) for e in events
        ]
        assert all(e.duty_id is not None for e in mapped.events), number  # matched to a duty
    other = _letter_input("MOM-019 Progress meeting", "contractor", [])
    none = await backend.extract(letters.build_request(other, b"%PDF-"))
    assert (none.status, none.records) == ("done", [])


async def test_scripted_letter_fields_carry_the_claim() -> None:
    backend = ScriptedDemoBackend(TRUTH)
    duties = [
        letters.LetterDuty(
            uuid.uuid4(), d.clause_ref, d.title, d.kind, d.trigger, None, "other_side"
        )
        for d in TRUTH.duties[DEVELOPER]
    ]

    async def fields(title: str) -> list[dict[str, str]]:
        loaded = _letter_input(title, "employer", duties)
        result = await backend.extract(letters.build_request(loaded, b"%PDF-"))
        return [record.fields for record in result.records]

    claim = next(
        f for f in await fields("NBC-0112 Some subject") if f["kind"] == "other_side_notice"
    )
    wanted = next(e for e in TRUTH.letter_events["NBC-0112"] if e.kind == "other_side_notice")
    assert claim["claimed_days"] == "45"
    assert claim["activity_codes"] == ", ".join(wanted.activity_codes) != ""
    # An event without a claim has no days or codes; an unknown letter has no event.
    own_side = next(
        f for f in await fields("NBC-0112 Some subject") if f["kind"] != "other_side_notice"
    )
    assert (own_side["claimed_days"], own_side["activity_codes"]) == ("", "")
    assert await fields("MOM-019 Progress meeting") == []


async def test_scripted_match_only_among_offered() -> None:
    backend = ScriptedDemoBackend(TRUTH)
    (a1, e1), (a2, e2), *_ = LINK_PAIRS
    ids = {e1: str(uuid.uuid4()), e2: str(uuid.uuid4()), "GEN-FAC": str(uuid.uuid4())}
    names = {e1: "Marine piling works", e2: "Marine dredging works", "GEN-FAC": "Facilities"}

    def element(code: str) -> MatchItem:
        return MatchItem(
            ids[code], element_text(type("E", (), {"code": code, "name": names[code]}))
        )

    request = MatchRequest(
        task=LINK_MATCH_TASK,
        left=[MatchItem(a1, f"{a1} — Quay wall piling"), MatchItem("A002", "A002 — Survey")],
        right=[element(e1), element("GEN-FAC")],  # e2 is not offered
        instructions=LINK_MATCH_INSTRUCTIONS,
    )
    result = await backend.match(request)
    assert result.status == "done"
    assert [(p.left_key, p.right_key) for p in result.pairs] == [(a1, ids[e1])]
    # a2 is not sent, so its pair is not made even with its element offered
    request.right.append(element(e2))
    again = await backend.match(request)
    assert [(p.left_key, p.right_key) for p in again.pairs] == [(a1, ids[e1])]
    assert a2 not in {i.key for i in request.left}


def _draft_request(language: str, role: ContractRole, docs: list[SourceDocument]) -> ExtractRequest:
    return ExtractRequest(
        task=DRAFT_TASK,
        documents=docs,
        instructions=draft_instructions(
            language, {"clause": "20.2.1"}, {"what": "x"}, {"due": "soon"}, [], role=role
        ),
        max_records=1,
    )


async def test_scripted_draft_in_the_request_language() -> None:
    backend = ScriptedDemoBackend(TRUTH)
    docs = [_doc("Contract, pages 1"), _doc("Letter, pages 1")]
    english = await backend.extract(_draft_request("en", "contractor", docs))
    arabic = await backend.extract(_draft_request("ar", "employer", docs))
    en, ar = english.records[0], arabic.records[0]
    assert "demo draft" in en.fields["body"]
    assert en.fields["addressee"] == "The Engineer"
    assert any("؀" <= ch <= "ۿ" for ch in ar.fields["body"])
    assert ar.fields["addressee"] == "المقاول"
    assert [c.document_id for c in en.citations] == [d.document_id for d in docs]


async def test_scripted_ask_answers_by_keyword_with_a_citation() -> None:
    backend = ScriptedDemoBackend(TRUTH)
    doc = _doc("Contract")
    delay = await backend.ask(AskRequest("Is the project delayed?", [doc], ""))
    assert delay.status == "answered"
    assert "critical path" in delay.parts[0].text
    assert TRUTH.slipped_chain[0][1] in delay.parts[0].text
    assert delay.parts[0].citations[0].document_id == doc.document_id
    other = await backend.ask(AskRequest("Who is the architect?", [doc], ""))
    assert other.parts[0].text == DEFAULT_ANSWER
    arabic = await backend.ask(AskRequest("ما هي التكلفة؟", [doc], ""))
    assert "Fusion" in arabic.parts[0].text


async def test_delay_answer_names_the_truths_critical_path() -> None:
    """The delay answer (EN and AR) names the slipped chain and the branch the critical path
    moved to, from the truth, so it says what the Schedule pages show."""
    backend = ScriptedDemoBackend(TRUTH)
    assert TRUTH.slipped_chain[0] == ("A034", "Villa internal walls")
    for question in ("Is the project delayed?", "هل يوجد تأخير في المشروع؟"):
        text = (await backend.ask(AskRequest(question, [], ""))).parts[0].text
        for code, name in (*TRUTH.slipped_chain, *TRUTH.critical_branch):
            assert f"{code} {name}" in text, (question, code)
        assert "quay wall" not in text.lower()
    empty = await ScriptedDemoBackend(EMPTY_TRUTH).ask(AskRequest("Any delay?", [], ""))
    assert "no demo schedule" in empty.parts[0].text


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("What's the latest cost?", COST),  # "latest" is not "late"
        ("Is the work late?", DELAY),
        ("How do the documents relate?", None),
        ("Has the quay wall slipped?", DELAY),
        ("When is the claim deadline?", NOTICE),
        ("ما هي مهلة الإشعار؟", NOTICE),
    ],
)
def test_topics_match_whole_words(question: str, topic: str | None) -> None:
    assert topic_of(question) == topic


def test_the_demo_model_is_free() -> None:
    assert claude_default_prices(MODEL) == (Decimal(0), Decimal(0))


async def test_scripted_never_says_fake() -> None:
    backend = ScriptedDemoBackend(TRUTH)
    doc = _doc("C2-COR-0291 Engineer's Instruction")
    outputs: list[object] = [
        await backend.ask(AskRequest(q, [doc], "")) for q in ("delay", "notice", "cost", "?")
    ]
    outputs.append(
        await backend.extract(register.build_request(_register_input("contractor"), [doc]))
    )
    outputs.append(await backend.extract(ExtractRequest(letters.TASK, [doc], "")))
    outputs.append(await backend.extract(_draft_request("en", "contractor", [doc])))
    outputs.append(await backend.extract(ExtractRequest("something_else", [doc], "")))
    outputs.append(await backend.match(MatchRequest(LINK_MATCH_TASK, [], [], "")))
    for out in outputs:
        assert "fake" not in repr(out).lower()


def test_demo_backend_rebuilds_the_truth_from_the_seed() -> None:
    backend = demo_backend(TODAY, 7)
    assert backend.truth == TRUTH
    assert demo_backend(TODAY, 7).truth is backend.truth  # cached in the process
    assert demo_backend(None, None).truth == EMPTY_TRUTH


async def _events(req: ConverseRequest) -> list[ConverseEvent]:
    return [e async for e in ScriptedDemoBackend(EMPTY_TRUTH).converse(req)]


def _turn(system: str, *messages: ConverseMessage) -> ConverseRequest:
    return ConverseRequest("agent_turn", system, list(messages), [])


async def test_scripted_agent_turn_steps_by_tool_results() -> None:
    """Step 1 reads the levelling and the past rates, step 2 calculates, step 3 answers with the
    figures of those results; the second message proposes the risk check of the front bid."""
    ask = ConverseMessage("user", "How do the bids compare?")
    levelling = {
        "bids": [
            {"id": "B1", "totals": {"corrected": "1000.00"}},
            {"id": "B2", "totals": {"corrected": "1250.50"}},
        ]
    }
    names = f"B1: Al\nB2: {TENDER_FRONT}"
    results = [
        ToolResult("c1", json.dumps(levelling) + f"\n<<<BIDDER TEXT\n{names}\nBIDDER TEXT>>>"),
        ToolResult(
            "c2", json.dumps({"rates": [{"rate": "320.00", "currency": "SAR", "unit": "m3"}]})
        ),
    ]
    first = await _events(_turn("", ask))
    assert [e.call.name for e in first if isinstance(e, ToolCallEvent)] == [
        "get_levelling",
        "get_past_rates",
    ]
    second = await _events(_turn("", ask, ConverseMessage("tool", tool_results=results)))
    calls = [e.call for e in second if isinstance(e, ToolCallEvent)]
    assert [(c.name, c.input) for c in calls] == [
        ("calculate", {"expression": "(1250.50 - 1000.00) / 1000.00 * 100"})
    ]
    calc = ToolResult("c3", json.dumps({"expression": "x", "result": "25.05"}))
    done = await _events(
        _turn(
            ANSWER_LANGUAGE_LINE.format(language="Arabic"),
            ask,
            ConverseMessage("tool", tool_results=[*results, calc]),
        )
    )
    text = "".join(e.text for e in done if isinstance(e, TextDelta))
    assert "1250.50" in text and "25.1" in text and "320.00" in text and TENDER_FRONT in text
    assert re.search(r"[؀-ۿ]", text) and text.rstrip().endswith("RECOMMENDS: none")
    assert isinstance(done[-1], TurnEnd) and (done[-1].model, done[-1].input_tokens) == (MODEL, 0)

    again = ConverseMessage("user", "Check the letter.")
    history = [ask, ConverseMessage("tool", tool_results=results), again]
    proposal = await _events(_turn("", *history))
    assert [(e.call.name, e.call.input) for e in proposal if isinstance(e, ToolCallEvent)] == [
        ("run_risk_check", {"bid_id": "B2"})
    ]


async def test_scripted_review_agrees_then_disagrees() -> None:
    def review(text: str, system: str = "") -> ConverseRequest:
        return ConverseRequest("agent_review", system, [ConverseMessage("user", text)], [])

    agree = "".join(
        e.text
        for e in await _events(review("TOOL RESULT (get_levelling): x"))
        if isinstance(e, TextDelta)
    )
    assert agree.startswith("VERDICT: agrees\nREASONS: ")
    disagree = "".join(
        e.text
        for e in await _events(review("TOOL RESULT (run_risk_check): wait", "reasons in Arabic"))
        if isinstance(e, TextDelta)
    )
    assert disagree.startswith("VERDICT: disagrees\nREASONS: ") and re.search(r"[؀-ۿ]", disagree)
