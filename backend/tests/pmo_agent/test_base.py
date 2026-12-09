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
