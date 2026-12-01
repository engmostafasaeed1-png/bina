import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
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
    # Table owner (superuser in dev): used only by Alembic migrations, the operator CLIs and test
    # fixtures. Empty is allowed so the api and worker run without owner rights; whatever needs it
    # calls ``require_owner_url``.
    database_owner_url: str = Field(default="", repr=False)
    s3_endpoint: str = "http://localhost:9000"
    s3_bucket: str = "bina-documents"
    s3_access_key: str
    s3_secret_key: SecretStr
    # SigV4 signing region and URL style. The defaults suit SeaweedFS/MinIO (dev, laptop, CI).
    # Huawei OBS: the bucket's real region (e.g. me-east-1) and "virtual" (bucket.endpoint).
    # With a region other than us-east-1, ensure_bucket cannot create a bucket (it sends no
    # LocationConstraint): production buckets are made by Terraform, never by the app.
    s3_region: str = "us-east-1"
    s3_addressing_style: Literal["path", "virtual"] = "path"
    oidc_issuer: str = "http://localhost:8080/realms/bina"
    oidc_audience: str = "bina-web"
    # Keycloak as reached from inside the container network, e.g. http://keycloak:8080/auth.
    # Empty means "derive it from the issuer". Token ``iss`` checks always use oidc_issuer.
    oidc_internal_url: str = ""
    # Confidential Keycloak client whose service account may only view and query users
    # (realm-management view-users, query-users): the read-only user directory.
    directory_client_id: str = "bina-directory"
    # Empty means "not configured": the directory then reports itself unavailable (503).
    directory_client_secret: SecretStr = SecretStr("")
    # Confidential Keycloak client that may create users and grant roles: given to the one-off
    # CLI containers only, never to the api or worker.
    provisioning_client_id: str = "manara-provisioning"
    provisioning_client_secret: SecretStr = SecretStr("")
    # Reverse proxies whose X-Forwarded-For names the caller: comma-separated addresses or
    # networks (CIDR), e.g. "172.30.241.10" or "10.0.0.0/8". The public submission route counts
    # requests per caller address (app.tenders.submission). Empty: the peer is the caller, so
    # behind a proxy every caller shares one count (a warning is logged at startup).
    trusted_proxies: str = ""
    # Key of the HMAC that turns a caller's address (and a token digest) into a rate-limit key,
    # so the counters never hold an address in a form that can be reversed by guessing. Any
    # long random string, e.g. `openssl rand -hex 32`. Empty: a random key per process (counts
    # then differ between api processes; a warning is logged at startup).
    submission_rate_key: SecretStr = SecretStr("")
    # Where people open Bina; links in reminder emails point here.
    public_app_url: str = "http://localhost:3000"
    # Reminder emails over SMTP (dev: the Compose Mailpit, no auth, no TLS).
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from: str = "Project 3D AI <reminders@bina.test>"
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_starttls: bool = False
    anthropic_api_key: SecretStr = SecretStr("")
    # Fernet key (urlsafe base64 of 32 bytes) that encrypts the AI providers' keys.
    # Unset or malformed: saving or using a stored key fails with ``secrets_key_missing``.
    secrets_key: SecretStr | None = None
    # No default: a deployment that forgot it must not silently serve scripted fake answers.
    # "settings": per company, the AI providers and the routing of jobs to them (with company
    # pins), under platform_settings' master switch and monthly cap. "claude": one Claude
    # backend with BINA_ANTHROPIC_API_KEY for every company. "fake": scripted answers.
    ai_backend: Literal["claude", "fake", "settings"]
    # No default either: the edition decides which licences a deployment accepts.
    edition: Literal["saas", "on_premise"]
    # The development licence signing key file (dev builds only): mounted read-only into the
    # one-off CLI containers that issue laptop licences, never into the api or worker.
    dev_licence_key_file: str = ""
    # Most model calls one link proposal job may make (BINA_PMO_AI_MATCH_MAX_CALLS): a hard cap
    # on live-model cost per import, whatever the size of the project.
    pmo_ai_match_max_calls: int = Field(default=40, ge=0)
    # The worker touches this file at the start of every round (BINA_WORKER_HEARTBEAT_FILE); a
    # container health check reads its age. Empty: no heartbeat file.
    worker_heartbeat_file: str = ""

    @model_validator(mode="after")
    def _claude_needs_a_key(self) -> Self:
        if self.ai_backend == "claude" and not self.anthropic_api_key.get_secret_value().strip():
            raise ValueError("BINA_ANTHROPIC_API_KEY must be set when BINA_AI_BACKEND is 'claude'")
        return self

    @field_validator("trusted_proxies")
    @classmethod
    def _proxies_are_networks(cls, value: str) -> str:
        for entry in value.split(","):
            if entry.strip():
                try:
                    ipaddress.ip_network(entry.strip(), strict=False)
                except ValueError:
                    raise ValueError(
                        "BINA_TRUSTED_PROXIES must list IP addresses or networks (CIDR)"
                    ) from None
        return value

    def require_owner_url(self) -> str:
        """The table owner's database URL, for migrations and operator commands only."""
        if not self.database_owner_url.strip():
            raise OwnerUrlMissing(
                "BINA_DATABASE_OWNER_URL is not set: this command needs the table owner's "
                "database URL. The api and worker never get it."
            )
        return self.database_owner_url


class OwnerUrlMissing(RuntimeError):
    """An owner-only command ran without BINA_DATABASE_OWNER_URL."""


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
