"""Development licences for the laptop's companies (ruling F10)."""

import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.config import Settings, get_settings
from app.licensing import keys
from app.licensing.envelope import decode
from app.licensing.payload import parse_payload
from app.platform.dev_licence import DevLicenceError, dev_key_id, issue_dev_licence

KEY_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "licence-dev-keys" / "dev-private.pem"


def _settings(key_file: str = str(KEY_FILE)) -> Settings:
    return get_settings().model_copy(update={"dev_licence_key_file": key_file})


def test_dev_licence_verifies_with_the_dev_build_key() -> None:
    tenant = uuid.uuid4()
    today = date(2026, 11, 27)
    text = issue_dev_licence(
        tenant, "Demo Co", 5, ["notices_claims", "pmo"], 365, settings=_settings(), today=today
    )
    key_id, raw = decode(text, keys.trusted_keys())
    payload, warnings = parse_payload(raw)
    assert key_id == dev_key_id() and keys.is_dev_key(key_id)
    assert payload.tenant_id == tenant
    assert (payload.edition, payload.seat_mode, payload.seats) == ("saas", "pooled", 5)
    assert payload.modules == ["notices_claims", "pmo"]
    assert (payload.starts_on, payload.ends_on) == (today, today + timedelta(days=365))
    assert "PRIVATE KEY" not in text


def test_dev_licence_refused_without_a_key_or_outside_a_dev_build(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tenant = uuid.uuid4()
    with pytest.raises(DevLicenceError, match="BINA_DEV_LICENCE_KEY_FILE"):
        issue_dev_licence(tenant, "Demo Co", 5, ["pmo"], 30, settings=_settings(""))
    with pytest.raises(DevLicenceError, match="cannot be read"):
        issue_dev_licence(tenant, "Demo Co", 5, ["pmo"], 30, settings=_settings(str(tmp_path)))
    with pytest.raises(DevLicenceError, match="Unknown modules"):
        issue_dev_licence(tenant, "Demo Co", 5, ["chess"], 30, settings=_settings())
    monkeypatch.setattr(keys, "is_dev_build", lambda: False)
    with pytest.raises(DevLicenceError, match="dev build"):
        issue_dev_licence(tenant, "Demo Co", 5, ["pmo"], 30, settings=_settings())
