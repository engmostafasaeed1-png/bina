"""Encryption of secrets stored in the database (the AI key), with BINA_SECRETS_KEY."""

import binascii

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

SECRETS_KEY_MISSING = "secrets_key_missing"
SECRET_UNREADABLE = "secret_unreadable"


class SecretsKeyMissing(RuntimeError):
    """BINA_SECRETS_KEY is unset or is not a Fernet key (urlsafe base64 of 32 bytes)."""

    code = SECRETS_KEY_MISSING

    def __init__(self) -> None:
        super().__init__(
            "BINA_SECRETS_KEY is not set or is not a valid key (urlsafe base64 of 32 bytes)."
        )


class SecretUnreadable(RuntimeError):
    """A stored secret was encrypted with another key, or is damaged."""

    code = SECRET_UNREADABLE

    def __init__(self) -> None:
        super().__init__("The stored secret cannot be decrypted with BINA_SECRETS_KEY.")


def _fernet() -> Fernet:
    key = get_settings().secrets_key
    raw = key.get_secret_value().strip() if key is not None else ""
    if not raw:
        raise SecretsKeyMissing
    try:
        return Fernet(raw)
    except (ValueError, binascii.Error):  # wrong length or not urlsafe base64
        raise SecretsKeyMissing from None


def encrypt(plain: str) -> bytes:
    return _fernet().encrypt(plain.encode("utf-8"))


def decrypt(token: bytes) -> str:
    fernet = _fernet()
    try:
        return fernet.decrypt(token).decode("utf-8")
    except InvalidToken:
        raise SecretUnreadable from None
