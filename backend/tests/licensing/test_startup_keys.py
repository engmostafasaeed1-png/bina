"""A release build that trusts no licence key refuses to start (API and worker)."""

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.licensing import _build, keys
from app.main import create_app
from app.worker import main as worker_main


def _public_pem() -> str:
    public = Ed25519PrivateKey.generate().public_key()
    return public.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode("ascii")


@pytest.fixture
def release_build(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_build, "BUILD", "release")
    monkeypatch.setattr(keys, "RELEASE_KEYS", {})


def test_dev_build_starts_without_release_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keys, "RELEASE_KEYS", {})
    keys.require_release_keys()


@pytest.mark.usefixtures("release_build")
def test_release_build_without_keys_refuses() -> None:
    with pytest.raises(RuntimeError, match="trusts no licence key"):
        keys.require_release_keys()


@pytest.mark.usefixtures("release_build")
def test_release_build_with_a_key_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keys, "RELEASE_KEYS", {"prod-1": _public_pem()})
    keys.require_release_keys()


@pytest.mark.usefixtures("release_build")
async def test_api_refuses_to_start() -> None:
    app = create_app()
    with pytest.raises(RuntimeError, match="trusts no licence key"):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.usefixtures("release_build")
async def test_worker_refuses_to_start() -> None:
    with pytest.raises(RuntimeError, match="trusts no licence key"):
        await worker_main.main()
