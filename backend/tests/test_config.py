import pytest
from pydantic import ValidationError

from app.config import OwnerUrlMissing, Settings


def test_env_vars_with_bina_prefix_populate_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BINA_DATABASE_URL", "postgresql+asyncpg://u:p@db/x")
    monkeypatch.setenv("BINA_DATABASE_OWNER_URL", "postgresql+asyncpg://o:p@db/x")
    monkeypatch.setenv("BINA_S3_ACCESS_KEY", "s3-access")
    monkeypatch.setenv("BINA_S3_SECRET_KEY", "s3-secret")
    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("BINA_OIDC_ISSUER", "http://kc/realms/other")
    monkeypatch.setenv("BINA_AI_BACKEND", "claude")
    monkeypatch.setenv("BINA_EDITION", "on_premise")

    settings = Settings()  # type: ignore[call-arg]

    assert settings.database_url == "postgresql+asyncpg://u:p@db/x"
    assert settings.database_owner_url == "postgresql+asyncpg://o:p@db/x"
    assert settings.oidc_issuer == "http://kc/realms/other"
    assert settings.ai_backend == "claude"
    assert settings.edition == "on_premise"
    assert settings.s3_access_key == "s3-access"
    assert settings.s3_secret_key.get_secret_value() == "s3-secret"
    assert settings.anthropic_api_key.get_secret_value() == "sk-test"
    assert "sk-test" not in repr(settings)
    assert "s3-secret" not in repr(settings)


_REQUIRED = {
    "database_url": "postgresql+asyncpg://u:p@db/x",
    "database_owner_url": "postgresql+asyncpg://o:p@db/x",
    "s3_access_key": "s3-access",
    "s3_secret_key": "s3-secret",
    "ai_backend": "fake",
    "edition": "saas",
}


@pytest.fixture
def no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neither BINA_* variables nor the .env file: only what the test passes counts."""
    for name in [*_REQUIRED, "anthropic_api_key"]:
        monkeypatch.delenv(f"BINA_{name.upper()}", raising=False)


def _settings(**overrides: str | None) -> Settings:
    values = {k: v for k, v in {**_REQUIRED, **overrides}.items() if v is not None}
    return Settings(_env_file=None, **values)  # type: ignore[arg-type,call-arg]


@pytest.mark.usefixtures("no_env")
@pytest.mark.parametrize("missing", ["ai_backend", "edition", "s3_access_key"])
def test_ai_backend_edition_and_s3_access_key_have_no_default(missing: str) -> None:
    with pytest.raises(ValidationError) as exc:
        _settings(**{missing: None})

    assert exc.value.errors()[0]["loc"] == (missing,)
    assert exc.value.errors()[0]["type"] == "missing"


@pytest.mark.usefixtures("no_env")
@pytest.mark.parametrize("key", ["", "   "])
def test_claude_backend_without_api_key_is_refused(key: str) -> None:
    with pytest.raises(ValidationError, match="BINA_ANTHROPIC_API_KEY must be set"):
        _settings(ai_backend="claude", anthropic_api_key=key)


@pytest.mark.usefixtures("no_env")
def test_fake_backend_needs_no_api_key() -> None:
    assert _settings(ai_backend="fake").ai_backend == "fake"
    assert _settings(ai_backend="claude", anthropic_api_key="sk-test").ai_backend == "claude"


_NEW = ("secrets_key", "oidc_internal_url", "provisioning_client_id", "provisioning_client_secret")


@pytest.mark.usefixtures("no_env")
def test_settings_load_without_owner_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """The api and worker run without owner rights; owner-only commands get a clear error."""
    for name in _NEW:
        monkeypatch.delenv(f"BINA_{name.upper()}", raising=False)
    settings = _settings(database_owner_url=None)

    assert settings.database_owner_url == ""
    assert settings.secrets_key is None
    assert settings.oidc_internal_url == ""
    assert settings.provisioning_client_id == "manara-provisioning"
    assert settings.provisioning_client_secret.get_secret_value() == ""
    with pytest.raises(OwnerUrlMissing, match="BINA_DATABASE_OWNER_URL is not set"):
        settings.require_owner_url()
    assert _settings().require_owner_url() == "postgresql+asyncpg://o:p@db/x"


@pytest.mark.usefixtures("no_env")
def test_secrets_key_is_secret() -> None:
    settings = _settings(secrets_key="fernet-key-do-not-print")
    assert "fernet-key-do-not-print" not in repr(settings)
