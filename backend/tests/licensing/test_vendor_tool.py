import json
import os
import stat
import subprocess
import sys
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_public_key,
)

from app.licensing import envelope
from app.licensing.keys import trusted_keys
from app.licensing.payload import parse_payload
from tests.licensing.conftest import DEV_PRIVATE_PEM

BACKEND = Path(__file__).parents[2]
TENANT = str(uuid.UUID(int=7))
DEV_KEY_ID = "dev-1"  # test-only literal; the release scan covers app/ and alembic/ only


def run(*args: str | Path) -> subprocess.CompletedProcess[str]:
    # No BINA_* settings: the tool must work with no .env and no configuration at all.
    env = {k: v for k, v in os.environ.items() if not k.startswith("BINA_")}
    return subprocess.run(
        [sys.executable, "-m", "tools.licence", *map(str, args)],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def issue_args(**overrides: str | None) -> list[str]:
    opts: dict[str, str | None] = {
        "--private-key": str(DEV_PRIVATE_PEM),
        "--key-id": DEV_KEY_ID,
        "--tenant": TENANT,
        "--customer": "Acme Contracting",
        "--edition": "saas",
        "--mode": "pooled",
        "--modules": "notices_claims,pmo",
        "--seats": "5",
        "--starts": "2026-01-01",
        "--ends": "2026-12-31",
    }
    opts.update(overrides)
    args = ["issue"]
    for flag, value in opts.items():
        if value is not None:
            args += [flag, value]
    return args


def test_keygen_writes_pair_and_refuses_overwrite(tmp_path: Path) -> None:
    first = run("keygen", "--out", tmp_path, "--key-id", "prod-1")

    assert first.returncode == 0, first.stderr
    private = tmp_path / "prod-1-private.pem"
    public = tmp_path / "prod-1-public.pem"
    assert b"PRIVATE KEY" in private.read_bytes()
    assert load_pem_public_key(public.read_bytes())
    if os.name == "posix":
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert "PRIVATE KEY" not in first.stdout + first.stderr

    before = private.read_bytes()
    second = run("keygen", "--out", tmp_path, "--key-id", "prod-1")

    assert second.returncode == 2
    assert private.read_bytes() == before
    assert "PRIVATE KEY" not in second.stdout + second.stderr


def test_issue_pooled_then_inspect_valid(tmp_path: Path) -> None:
    out = tmp_path / "acme.bina-licence"
    result = run(*issue_args(), "--out", out)
    assert result.returncode == 0, result.stderr

    public = tmp_path / "dev-public.pem"
    key = trusted_keys()[DEV_KEY_ID]
    public.write_bytes(key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    inspected = run("inspect", out, "--public-key", public)

    assert inspected.returncode == 0, inspected.stderr
    assert "signature: valid" in inspected.stdout
    assert inspected.stdout.startswith(f"key: {DEV_KEY_ID}\n")
    body = inspected.stdout.split("\n", 1)[1].rsplit("signature:", 1)[0]
    data = json.loads(body)
    assert data["tenant_id"] == TENANT
    assert data["seat_mode"] == "pooled"
    assert data["seats"] == 5
    assert data["modules"] == ["notices_claims", "pmo"]
    assert data["grace_days"] == 30
    assert data["licence_id"]
    assert data["issued_at"].endswith("+00:00")

    unchecked = run("inspect", out)
    assert unchecked.returncode == 0
    assert "signature: not checked" in unchecked.stdout


def test_issue_per_module_counts() -> None:
    result = run(
        *issue_args(
            **{"--mode": "per_module", "--modules": "notices_claims=5,pmo=2", "--seats": None}
        )
    )

    assert result.returncode == 0, result.stderr
    _, raw = envelope.decode(result.stdout, trusted_keys())
    payload, warnings = parse_payload(raw)
    assert payload.modules == {"notices_claims": 5, "pmo": 2}
    assert payload.seats is None
    assert warnings == []


def test_issue_rejects_unknown_mode_exit_2() -> None:
    result = run(*issue_args(**{"--mode": "bogus"}))

    assert result.returncode == 2
    assert result.stdout == ""


def test_issue_validation_errors_exit_2_without_key_material() -> None:
    cases = [
        issue_args(**{"--modules": "notices_claims,crm"}),  # unknown module
        issue_args(**{"--seats": None}),  # pooled needs seats
        issue_args(**{"--modules": "notices_claims=3"}),  # pooled takes no counts
        issue_args(**{"--mode": "per_module", "--seats": None}),  # per_module needs counts
        issue_args(**{"--starts": "2027-01-01"}),  # starts after ends
        issue_args(**{"--tenant": "not-a-uuid"}),
        issue_args(**{"--private-key": str(BACKEND / "missing.pem")}),
        issue_args(**{"--private-key": str(BACKEND / "pyproject.toml")}),  # not a key
        issue_args(**{"--key-id": "bad id/../x"}),
    ]
    for args in cases:
        result = run(*args)
        assert result.returncode == 2, args
        assert result.stdout == "", args
        assert "PRIVATE KEY" not in result.stderr, args
        assert len(result.stderr.strip().splitlines()) == 1, (args, result.stderr)


def test_inspect_with_wrong_public_key_invalid(tmp_path: Path) -> None:
    out = tmp_path / "acme.bina-licence"
    assert run(*issue_args(), "--out", out).returncode == 0
    run("keygen", "--out", tmp_path, "--key-id", "other")

    result = run("inspect", out, "--public-key", tmp_path / "other-public.pem")

    assert result.returncode == 0, result.stderr
    assert "signature: invalid" in result.stdout


def test_issued_file_decodes_in_backend() -> None:
    result = run(*issue_args(), "--notes", "pilot", "--grace-days", "10")

    assert result.returncode == 0, result.stderr
    key_id, raw = envelope.decode(result.stdout, trusted_keys())
    payload, _ = parse_payload(raw)
    assert key_id == DEV_KEY_ID
    assert payload.notes == "pilot"
    assert payload.grace_days == 10
    assert payload.licence_id  # a generated UUID


def test_inspect_garbage_file_exit_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.bina-licence"
    bad.write_text("hello")

    result = run("inspect", bad)

    assert result.returncode == 2


def test_importing_tool_does_not_load_app_config() -> None:
    code = (
        "import sys; import tools.licence, tools.licence.cli; "
        "bad = [m for m in ('app.config', 'app.db', 'sqlalchemy') if m in sys.modules]; "
        "sys.exit(1 if bad else 0)"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("BINA_")}
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
