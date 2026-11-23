import pytest
from pydantic import ValidationError

from app.config import Settings

KEY_TAIL = "REALKEYTAIL1234567890abcdef"


def test_validation_error_does_not_echo_secret_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BINA_AI_BACKEND", raising=False)
    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", f"sk-ant-test-{KEY_TAIL}")
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert "ai_backend" in str(exc.value)
    assert KEY_TAIL[-12:] not in str(exc.value)
