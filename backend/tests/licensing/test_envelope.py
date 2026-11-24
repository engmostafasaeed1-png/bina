import base64
import importlib
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.licensing import _build, envelope, keys
from app.licensing.envelope import LicenceFileError

BACKEND = Path(__file__).parents[2]


def test_round_trip_with_dev_key(dev_private_key: Ed25519PrivateKey) -> None:
    text = envelope.encode(b'{"a": 1}', "dev-1", dev_private_key)

    assert text.splitlines()[0] == "Bina licence v1"
    assert len(text.splitlines()) == 4
    assert envelope.decode(text, keys.trusted_keys()) == ("dev-1", b'{"a": 1}')


def test_tampered_payload_is_bad_signature(dev_private_key: Ed25519PrivateKey) -> None:
    lines = envelope.encode(b'{"a": 1}', "dev-1", dev_private_key).splitlines()
    payload = lines[2].removeprefix("payload: ")
    flipped = ("B" if payload[0] != "B" else "C") + payload[1:]
    lines[2] = f"payload: {flipped}"

    with pytest.raises(LicenceFileError) as exc:
        envelope.decode("\n".join(lines) + "\n", keys.trusted_keys())
    assert exc.value.code == "bad_signature"


def test_unknown_key_id_is_untrusted(dev_private_key: Ed25519PrivateKey) -> None:
    text = envelope.encode(b"{}", "someone-else", dev_private_key)

    with pytest.raises(LicenceFileError) as exc:
        envelope.decode(text, keys.trusted_keys())
    assert exc.value.code == "untrusted_key"


def test_dev_build_trusts_dev_key() -> None:
    assert _build.BUILD == "dev"
    assert keys.is_dev_build()
    assert "dev-1" in keys.trusted_keys()
    assert keys.is_dev_key("dev-1")
    assert not keys.is_dev_key("prod-1")


def test_release_build_trusts_only_release_keys(
    monkeypatch: pytest.MonkeyPatch, dev_private_key: Ed25519PrivateKey
) -> None:
    text = envelope.encode(b"{}", "dev-1", dev_private_key)
    monkeypatch.setattr(_build, "BUILD", "release")
    # `None` in sys.modules makes importing dev_keys raise ImportError, as in the image.
    monkeypatch.setitem(sys.modules, "app.licensing.dev_keys", None)

    assert "dev-1" not in keys.trusted_keys()
    assert not keys.is_dev_key("dev-1")
    with pytest.raises(LicenceFileError) as exc:
        envelope.decode(text, keys.trusted_keys())
    assert exc.value.code == "untrusted_key"


def test_no_env_var_enables_dev_key(
    monkeypatch: pytest.MonkeyPatch, dev_private_key: Ed25519PrivateKey
) -> None:
    monkeypatch.setattr(_build, "BUILD", "release")
    monkeypatch.setitem(sys.modules, "app.licensing.dev_keys", None)
    monkeypatch.setenv("BINA_BUILD", "dev")
    monkeypatch.setenv("BINA_LICENCE_KEY", "dev-1")
    monkeypatch.setenv("BINA_ALLOW_DEV_LICENCE", "1")
    monkeypatch.setenv("BINA_LICENCE_DEV", "true")
    importlib.reload(keys)  # nothing is read at import time either

    assert "dev-1" not in keys.trusted_keys()
    assert not keys.is_dev_build()
    text = envelope.encode(b"{}", "dev-1", dev_private_key)
    with pytest.raises(LicenceFileError) as exc:
        envelope.decode(text, keys.trusted_keys())
    assert exc.value.code == "untrusted_key"


def test_garbage_and_oversize_are_not_a_licence(dev_private_key: Ed25519PrivateKey) -> None:
    trusted = keys.trusted_keys()
    good = envelope.encode(b"{}", "dev-1", dev_private_key)
    good_lines = good.splitlines()
    oversize_payload = base64.urlsafe_b64encode(b"x" * 70_000).decode().rstrip("=")
    cases = [
        "",
        "hello",
        "Bina licence v2\nkey: dev-1\npayload: e30\nsignature: e30\n",
        "\n".join(good_lines[:3]) + "\n",
        "\n".join([*good_lines, "extra: line"]) + "\n",
        f"Bina licence v1\nkey: dev-1\npayload: !!!notbase64\nsignature: {good_lines[3][11:]}\n",
        f"Bina licence v1\nkey: dev-1\npayload: {oversize_payload}\nsignature: e30\n",
    ]
    for text in cases:
        with pytest.raises(LicenceFileError) as exc:
            envelope.decode(text, trusted)
        assert exc.value.code == "not_a_licence", text[:40]


def test_dockerignore_excludes_dev_keys_and_tests() -> None:
    lines = {
        line.strip()
        for line in (BACKEND / ".dockerignore").read_text().splitlines()
        if line.strip()
    }

    assert {"tests/", "tools/", "**/*.pem"} <= lines


def test_dockerfile_release_stage_removes_dev_keys() -> None:
    dockerfile = (BACKEND / "Dockerfile").read_text()

    assert "ARG BINA_BUILD=release" in dockerfile
    assert "rm -f app/licensing/dev_keys.py" in dockerfile
    assert '= "release"' in dockerfile
    assert "app/licensing/_build.py" in dockerfile
    assert "grep -rIl" in dockerfile and "PRIVATE KEY" in dockerfile
