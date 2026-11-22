from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Backend settings, read from BINA_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="BINA_", env_file=".env", extra="ignore")

    database_url: str = Field(repr=False)
    s3_endpoint: str = "http://localhost:9000"
    s3_bucket: str = "bina-documents"
    s3_access_key: str = "minioadmin"
    s3_secret_key: SecretStr
    oidc_issuer: str = "http://localhost:8080/realms/bina"
    oidc_audience: str = "bina-web"
    anthropic_api_key: SecretStr = SecretStr("")
    ai_backend: Literal["claude", "fake"] = "fake"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
