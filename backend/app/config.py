from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Backend settings, read from BINA_* environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="BINA_",
        env_file=(_REPO_ROOT_ENV, ".env"),
        extra="ignore",
        # Validation errors must never echo input values: they include secrets (API key, DB URLs).
        hide_input_in_errors=True,
    )

    # Runtime connection as the non-owner role bina_app, so row-level security applies.
    database_url: str = Field(repr=False)
    # Table owner (superuser in dev): used only by Alembic migrations and test fixtures.
    database_owner_url: str = Field(repr=False)
    s3_endpoint: str = "http://localhost:9000"
    s3_bucket: str = "bina-documents"
    s3_access_key: str
    s3_secret_key: SecretStr
    oidc_issuer: str = "http://localhost:8080/realms/bina"
    oidc_audience: str = "bina-web"
    anthropic_api_key: SecretStr = SecretStr("")
    # No default: a deployment that forgot it must not silently serve scripted fake answers.
    ai_backend: Literal["claude", "fake"]

    @model_validator(mode="after")
    def _claude_needs_a_key(self) -> Self:
        if self.ai_backend == "claude" and not self.anthropic_api_key.get_secret_value().strip():
            raise ValueError("BINA_ANTHROPIC_API_KEY must be set when BINA_AI_BACKEND is 'claude'")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
