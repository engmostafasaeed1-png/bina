"""S3 client settings: region, addressing style and checksum mode (no network)."""

import aioboto3
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.documents import storage
from app.documents.storage import ObjectStore

_REQUIRED = {
    "database_url": "postgresql+asyncpg://u:p@db/x",
    "s3_access_key": "s3-access",
    "s3_secret_key": "s3-secret",
    "ai_backend": "fake",
    "edition": "saas",
}


@pytest.fixture(autouse=True)
def no_s3_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BINA_S3_REGION", "BINA_S3_ADDRESSING_STYLE"):
        monkeypatch.delenv(name, raising=False)


def _settings(**overrides: str) -> Settings:
    return Settings(_env_file=None, **{**_REQUIRED, **overrides})  # type: ignore[arg-type,call-arg]


def test_defaults_keep_the_dev_behaviour() -> None:
    settings = _settings()

    assert settings.s3_region == "us-east-1"
    assert settings.s3_addressing_style == "path"


def test_region_and_style_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BINA_S3_REGION", "me-east-1")
    monkeypatch.setenv("BINA_S3_ADDRESSING_STYLE", "virtual")

    settings = Settings(_env_file=None, **_REQUIRED)  # type: ignore[arg-type,call-arg]

    assert settings.s3_region == "me-east-1"
    assert settings.s3_addressing_style == "virtual"


def test_unknown_addressing_style_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        _settings(s3_addressing_style="auto-ish")

    assert exc.value.errors()[0]["loc"] == ("s3_addressing_style",)


def test_store_defaults_are_us_east_1_path_with_checksums_when_required() -> None:
    store = ObjectStore(endpoint="http://s3:9000", bucket="b", access_key="a", secret_key="s")
    config = store.client_config()

    assert store._region == "us-east-1"
    assert config.signature_version == "s3v4"
    assert config.s3 == {"addressing_style": "path"}
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"


def test_from_settings_passes_region_and_style(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(s3_region="me-east-1", s3_addressing_style="virtual")
    monkeypatch.setattr(storage, "get_settings", lambda: settings)

    store = ObjectStore.from_settings()

    assert store._region == "me-east-1"
    assert store.client_config().s3 == {"addressing_style": "virtual"}
    assert store.client_config().request_checksum_calculation == "when_required"


async def test_client_is_built_with_region_and_config(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    class _Client:
        async def __aenter__(self) -> "_Client":
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    class _Session:
        def client(self, service: str, **kwargs: object) -> _Client:
            seen.update(kwargs, service=service)
            return _Client()

    monkeypatch.setattr(aioboto3, "Session", _Session)
    store = ObjectStore(
        endpoint="https://obs.example",
        bucket="b",
        access_key="a",
        secret_key="s",
        region="me-east-1",
        addressing_style="virtual",
    )

    await store._s3()
    await store.aclose()

    assert seen["service"] == "s3"
    assert seen["region_name"] == "me-east-1"
    config = seen["config"]
    assert config.s3 == {"addressing_style": "virtual"}  # type: ignore[attr-defined]
    assert config.response_checksum_validation == "when_required"  # type: ignore[attr-defined]
