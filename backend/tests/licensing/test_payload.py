import json

import pytest

from app.licensing.envelope import LicenceFileError
from app.licensing.payload import parse_payload
from tests.licensing.conftest import payload_bytes, payload_dict


def _code(raw: bytes) -> str:
    with pytest.raises(LicenceFileError) as exc:
        parse_payload(raw)
    return exc.value.code


def test_unknown_module_ignored_with_warning() -> None:
    raw = payload_bytes(seat_mode="per_module", seats=None, modules={"notices_claims": 5, "crm": 3})

    payload, warnings = parse_payload(raw)

    assert payload.modules == {"notices_claims": 5}
    assert warnings == ["Unknown module 'crm' ignored"]


def test_unknown_module_in_pooled_list_is_dropped() -> None:
    payload, warnings = parse_payload(payload_bytes(modules=["pmo", "crm"]))

    assert payload.modules == ["pmo"]
    assert warnings == ["Unknown module 'crm' ignored"]


def test_pooled_needs_seats() -> None:
    assert _code(payload_bytes(seats=None)) == "invalid_payload"
    assert _code(payload_bytes(seats=0)) == "invalid_payload"
    assert _code(payload_bytes(modules={"pmo": 2})) == "invalid_payload"


def test_per_module_needs_positive_counts_by_module() -> None:
    assert _code(payload_bytes(seat_mode="per_module", seats=None, modules={"pmo": 0})) == (
        "invalid_payload"
    )
    assert _code(payload_bytes(seat_mode="per_module", seats=None, modules=["pmo"])) == (
        "invalid_payload"
    )


def test_ends_before_starts_rejected() -> None:
    assert _code(payload_bytes(starts_on="2026-06-01", ends_on="2026-05-31")) == "invalid_payload"
    payload, _ = parse_payload(payload_bytes(starts_on="2026-06-01", ends_on="2026-06-01"))
    assert payload.starts_on == payload.ends_on


def test_grace_days_defaults_to_30() -> None:
    payload, _ = parse_payload(payload_bytes())

    assert payload.grace_days == 30
    assert payload.notes == ""
    assert _code(payload_bytes(grace_days=366)) == "invalid_payload"
    assert _code(payload_bytes(grace_days=-1)) == "invalid_payload"
    assert parse_payload(payload_bytes(grace_days=0))[0].grace_days == 0


def test_naive_issued_at_rejected() -> None:
    assert _code(payload_bytes(issued_at="2026-01-01T00:00:00")) == "invalid_payload"


def test_licence_id_length_and_garbage_json() -> None:
    assert _code(payload_bytes(licence_id="")) == "invalid_payload"
    assert _code(payload_bytes(licence_id="x" * 101)) == "invalid_payload"
    assert _code(b"not json") == "invalid_payload"
    assert _code(b"\xff\xfe") == "invalid_payload"
    assert _code(json.dumps([payload_dict()]).encode()) == "invalid_payload"


def test_deeply_nested_json_is_invalid_payload() -> None:
    assert _code(b"[" * 100_000) == "invalid_payload"
