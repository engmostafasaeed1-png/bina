"""Which public keys this build trusts. The dev key exists only in a dev build.

The build flavour is a constant (`_build.BUILD`) rewritten by the release Docker stage, and
`dev_keys` is deleted from the release image, so no runtime setting can enable the dev key.
"""

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from app.licensing import _build

# Key id -> PEM of the vendor's production public keys. Empty until the owner runs
# `python -m tools.licence keygen` and pastes the public half here.
RELEASE_KEYS: dict[str, str] = {}


def _load(pem: str) -> Ed25519PublicKey:
    key = load_pem_public_key(pem.encode("ascii"))
    if not isinstance(key, Ed25519PublicKey):
        raise TypeError("licence keys must be Ed25519 public keys")
    return key


def is_dev_build() -> bool:
    return _build.BUILD == "dev"


def is_dev_key(key_id: str) -> bool:
    """True only in a dev build, for the committed dev key. Drives the dev-licence banner."""
    if not is_dev_build():
        return False
    from app.licensing.dev_keys import DEV_KEY_ID

    return key_id == DEV_KEY_ID


def require_release_keys() -> None:
    """Refuse to start a release build that trusts no key: it could never accept a licence, so
    every tenant would stay unlicensed. Called first by the API and the worker at startup."""
    if not is_dev_build() and not RELEASE_KEYS:
        raise RuntimeError(
            "This release build trusts no licence key: RELEASE_KEYS in app/licensing/keys.py is "
            "empty. Embed the vendor's production public key before releasing "
            "(see docs/operations/licensing.md)."
        )


def trusted_keys() -> dict[str, Ed25519PublicKey]:
    keys = {key_id: _load(pem) for key_id, pem in RELEASE_KEYS.items()}
    if is_dev_build():
        from app.licensing.dev_keys import DEV_KEY_ID, DEV_PUBLIC_KEY

        keys[DEV_KEY_ID] = _load(DEV_PUBLIC_KEY)
    return keys
