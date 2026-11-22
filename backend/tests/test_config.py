import pytest

from app.config import Settings


def test_env_vars_with_bina_prefix_populate_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BINA_DATABASE_URL", "postgresql+asyncpg://u:p@db/x")
    monkeypatch.setenv("BINA_DATABASE_OWNER_URL", "postgresql+asyncpg://o:p@db/x")
    monkeypatch.setenv("BINA_S3_SECRET_KEY", "s3-secret")
    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("BINA_OIDC_ISSUER", "http://kc/realms/other")
    monkeypatch.setenv("BINA_AI_BACKEND", "claude")

    settings = Settings()  # type: ignore[call-arg]

    assert settings.database_url == "postgresql+asyncpg://u:p@db/x"
    assert settings.database_owner_url == "postgresql+asyncpg://o:p@db/x"
    assert settings.oidc_issuer == "http://kc/realms/other"
    assert settings.ai_backend == "claude"
    assert settings.s3_secret_key.get_secret_value() == "s3-secret"
    assert settings.anthropic_api_key.get_secret_value() == "sk-test"
    assert "sk-test" not in repr(settings)
    assert "s3-secret" not in repr(settings)
