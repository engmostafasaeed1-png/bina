"""The `.bina-licence` file: four UTF-8 text lines, an Ed25519 signature over the payload bytes.

Bina licence v1
key: <key_id>
payload: <base64url of the JSON payload bytes, no padding>
signature: <base64url of the Ed25519 signature over those exact payload bytes>
"""

import base64
import binascii
from collections.abc import Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

MAX_BYTES = 64 * 1024
_HEADER = "Bina licence v1"


class LicenceFileError(Exception):
    """A licence file or payload was refused; `code` is the machine-readable reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    if not text or not text.isascii() or "=" in text:
        raise LicenceFileError("not_a_licence")
    try:
        return base64.b64decode(
            text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4), validate=True
        )
    except (binascii.Error, ValueError) as exc:
        raise LicenceFileError("not_a_licence") from exc


def encode(payload_bytes: bytes, key_id: str, private_key: Ed25519PrivateKey) -> str:
    signature = private_key.sign(payload_bytes)
    return (
        f"{_HEADER}\nkey: {key_id}\npayload: {_b64(payload_bytes)}\nsignature: {_b64(signature)}\n"
    )


def decode(text: str, trusted: Mapping[str, Ed25519PublicKey]) -> tuple[str, bytes]:
    """Return `(key_id, payload_bytes)` after checking the signature against a trusted key."""
    if len(text.encode("utf-8", errors="replace")) > MAX_BYTES:
        raise LicenceFileError("not_a_licence")
    lines = text.removeprefix("﻿").rstrip().splitlines()
    if len(lines) != 4 or lines[0] != _HEADER:
        raise LicenceFileError("not_a_licence")
    fields: list[str] = []
    for line, name in zip(lines[1:], ("key", "payload", "signature"), strict=True):
        prefix = f"{name}: "
        if not line.startswith(prefix):
            raise LicenceFileError("not_a_licence")
        fields.append(line[len(prefix) :])
    key_id, payload_text, signature_text = fields
    payload = _unb64(payload_text)
    signature = _unb64(signature_text)
    public_key = trusted.get(key_id)
    if public_key is None:
        raise LicenceFileError("untrusted_key")
    try:
        public_key.verify(signature, payload)
    except InvalidSignature as exc:
        raise LicenceFileError("bad_signature") from exc
    return key_id, payload
