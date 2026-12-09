"""The PMO agent's result framework: a head that is too long is cut by rows, never as text."""

import json
import uuid
from typing import Any

from app.auth import CurrentUser
from app.pmo_agent.tools.base import MAX_RESULT_CHARS, PmoToolContext, result


def _ctx() -> PmoToolContext:
    tenant = uuid.uuid4()
    user = CurrentUser(user_id="u", tenant_id=tenant, email="", roles=frozenset({"admin"}))
    return PmoToolContext(tenant, user, None, frozenset({"pmo"}), True)


def test_long_head_is_cut_by_rows_and_stays_valid_json() -> None:
    rows = [{"id": f"CR:{n:03d}", "approved": False, "due": "2026-01-01"} for n in range(300)]
    data: dict[str, Any] = {"gaps": [], "finish": {"days_late": 3}, "records": rows}
    texts = [(str(r["id"]), f"title {r['id']}") for r in rows]
    out = result(_ctx(), data, texts)
    assert len(out.content) <= MAX_RESULT_CHARS
    head = json.loads(out.content.split("\n")[0])
    assert head["gaps"] == ["truncated"] and head["finish"] == {"days_late": 3}
    assert head["truncated"]["records"] == 300 - len(head["records"]) > 0
    assert "CR:299: title" not in out.content  # the lines of dropped rows go too
    assert len(data["records"]) == 300  # the caller's data is left alone


def test_long_head_without_text_fits() -> None:
    data: dict[str, Any] = {"items": [{"id": str(n), "v": "x" * 20} for n in range(300)]}
    out = result(_ctx(), data)
    assert len(out.content) <= MAX_RESULT_CHARS
    head = json.loads(out.content)
    assert "truncated" in head and "gaps" not in head


def test_short_head_is_untouched() -> None:
    out = result(_ctx(), {"gaps": [], "rows": [{"id": "A"}]})
    assert json.loads(out.content) == {"gaps": [], "rows": [{"id": "A"}]}


def test_huge_non_list_value_gives_a_valid_error() -> None:
    out = result(_ctx(), {"gaps": ["x"], "note": "y" * 5000}, [("A", "text")])
    assert out.is_error and not out.untrusted
    head = json.loads(out.content)
    assert head["error"] == "result_too_large" and head["gaps"] == ["x"]
    assert len(out.content) <= MAX_RESULT_CHARS


def test_head_at_the_edge_of_the_text_budget_is_never_cut_raw() -> None:
    long_text = [("R1", "t" * 6000)]  # a block that takes all the room it is given
    for target in (1997, 1998, 1999, 2000, 2001, 2002):
        base: dict[str, Any] = {"gaps": [], "rows": [{"id": "R1", "pad": ""}, {"id": "R2"}]}
        pad = target - len(json.dumps(base, separators=(",", ":")))
        base["rows"][0]["pad"] = "x" * pad
        assert len(json.dumps(base, separators=(",", ":"))) == target
        out = result(_ctx(), base, long_text)
        assert len(out.content) <= MAX_RESULT_CHARS
        head = json.loads(out.content.split(chr(10))[0])  # a raw cut would not parse
        assert (len(head["rows"]) == 2) == (target <= 1999)  # up to the budget it is untouched


async def test_filter_cpi_below_must_be_a_number() -> None:
    from app.pmo_agent.tools import run_tool

    for bad in ("0.9", True, None):
        out = await run_tool(_ctx(), "get_portfolio", {"filter_cpi_below": bad})
        assert out.is_error and json.loads(out.content)["error"] == "invalid_input"


def test_codes_the_id_grammar_cannot_carry_get_numbered_ids() -> None:
    from app.pmo_agent.prompts import AGENT_ID_PATTERN
    from app.pmo_agent.tools.lists import ref_id

    ctx = _ctx()
    odd = ["CO 0012", "CR#12", "ص/123", "X" * 60]
    ids = [ref_id(ctx, "CR:", code) for code in odd]

    assert ids == ["CR:X1", "CR:X2", "CR:X3", "CR:X4"]
    assert all(AGENT_ID_PATTERN.fullmatch(i) for i in ids)
    assert ref_id(ctx, "CR:", "CO 0012") == "CR:X1"  # the same record, the same id, any call
    assert ref_id(ctx, "CR:", "CR-12") == "CR:CR-12"  # a plain code stays as it is
    assert ref_id(ctx, "A:", "A1200.5/b_2") == "A:A1200.5/b_2"

    out = result(ctx, {"records": [{"id": i} for i in ids], "gaps": []}, [(ids[0], "Delay claim")])
    head, _, block = out.content.partition(chr(10))
    assert not any(code in head for code in odd)  # the raw codes never reach the head
    assert "CR:X1: CO 0012 \u2014 Delay claim" in block
    assert f"CR:X4: {'X' * 60}" in block  # an id the head names without a line gets one
    assert "ص/123" in block


def test_a_code_of_exactly_the_limit_keeps_its_own_id() -> None:
    from app.pmo_agent.tools.lists import MAX_CODE_CHARS, ref_id

    ctx = _ctx()
    assert ref_id(ctx, "M:", "M" * MAX_CODE_CHARS) == "M:" + "M" * MAX_CODE_CHARS
    assert ref_id(ctx, "M:", "M" * (MAX_CODE_CHARS + 1)) == "M:X1"


def test_a_real_code_shaped_like_a_numbered_id_cannot_collide() -> None:
    from app.pmo_agent.tools.lists import record_ref, ref_id

    ctx = _ctx()
    pid = uuid.uuid4()
    odd, real = "CO 0012", "X1"
    odd_id = ref_id(ctx, "CR:", odd)
    real_id = ref_id(ctx, "CR:", real)
    assert odd_id != real_id and {odd_id, real_id} == {"CR:X1", "CR:X2"}
    assert ref_id(ctx, "CR:", real) == real_id and ref_id(ctx, "CR:", odd) == odd_id

    refs = {odd_id: record_ref(pid, odd, "a"), real_id: record_ref(pid, real, "b")}
    out = result(ctx, {"records": [{"id": odd_id}, {"id": real_id}], "gaps": []}, refs=refs)
    assert out.content and set(ctx.refs) == {odd_id, real_id}
    assert ctx.refs[odd_id].href.endswith("record=CO%200012")
    assert ctx.refs[real_id].href.endswith("record=X1")
