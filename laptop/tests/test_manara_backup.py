"""Tests for laptop/db/manara_backup.py, the backup encryption (AES-256-GCM chunks, scrypt key).

Run them with the controller's runner (Linux, cryptography installed):
    bash .superpowers/sdd/2026-11-27-plan-06-laptop-demo-poc/test-in-docker.sh \
        python -m pytest -q -p no:cacheprovider /repo/laptop/tests/test_manara_backup.py
"""

import importlib.util
import io
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "db" / "manara_backup.py"
_spec = importlib.util.spec_from_file_location("manara_backup", SCRIPT)
assert _spec is not None and _spec.loader is not None
mb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mb)

PASS = "correct horse battery staple"
FAST = {"chunk_size": 1000, "n": 1 << 10}  # small chunks and a cheap KDF keep the tests quick
mb.ACCEPTED_KDF = mb.ACCEPTED_KDF | {(1 << 10, mb.SCRYPT_R, mb.SCRYPT_P)}  # FAST's, tests only


def _encrypt(data: bytes, part: str = "bina.dump", backup_id: str = "b1") -> bytes:
    out = io.BytesIO()
    mb.encrypt(io.BytesIO(data), out, PASS, part, backup_id, **FAST)
    return out.getvalue()


def _decrypt(blob: bytes, passphrase: str = PASS, **kwargs: str) -> bytes:
    out = io.BytesIO()
    mb.decrypt(io.BytesIO(blob), out, passphrase, **kwargs)
    return out.getvalue()


@pytest.mark.parametrize("size", [0, 1, 999, 1000, 1001, 5500])
def test_round_trip(size: int) -> None:
    data = os.urandom(size)
    blob = _encrypt(data)
    assert data not in blob or size == 0
    assert _decrypt(blob, part="bina.dump", backup_id="b1") == data


def test_flipped_byte_refused_anywhere() -> None:
    data = os.urandom(3500)
    blob = _encrypt(data)
    # The header (part, salt, KDF settings), a nonce, a tag, ciphertext: every byte counts.
    for position in (10, 40, len(blob) // 2, len(blob) - 1):
        tampered = bytearray(blob)
        tampered[position] ^= 0x01
        with pytest.raises(mb.BackupError):
            _decrypt(bytes(tampered))


def test_wrong_passphrase_refused() -> None:
    blob = _encrypt(b"secret rows")
    with pytest.raises(mb.BackupError, match="passphrase"):
        _decrypt(blob, passphrase="not the passphrase")


def test_truncated_reordered_or_extended_refused() -> None:
    blob = _encrypt(os.urandom(3500))
    for broken in (blob[:-5], blob[: len(blob) // 2], blob + b"x"):
        with pytest.raises(mb.BackupError):
            _decrypt(broken)


def _records(blob: bytes) -> tuple[bytes, list[bytes]]:
    """The magic, length and header, then each chunk record (flag, length, nonce, sealed)."""
    (length,) = struct.unpack(">I", blob[8:12])
    head, rest = blob[: 12 + length], blob[12 + length :]
    records = []
    while rest:
        _, size = struct.unpack(">BI", rest[:5])
        end = 5 + 12 + size
        records.append(rest[:end])
        rest = rest[end:]
    return head, records


def test_swapped_chunks_refused() -> None:
    head, records = _records(_encrypt(os.urandom(3500)))
    assert len(records) == 4
    records[1], records[2] = records[2], records[1]
    with pytest.raises(mb.BackupError, match="changed or damaged"):
        _decrypt(head + b"".join(records))


def test_dropping_the_last_whole_chunk_is_truncation() -> None:
    head, records = _records(_encrypt(os.urandom(3500)))
    assert records[-1][0] == 1 and all(r[0] == 0 for r in records[:-1])  # the final flag
    with pytest.raises(mb.BackupError, match="truncated"):
        _decrypt(head + b"".join(records[:-1]))


def test_only_the_written_key_settings_are_accepted() -> None:
    """The header is read before it is authenticated: a changed n must not make restore derive
    a key with a GiB of memory, so it is refused before any derivation."""
    blob = _encrypt(b"rows")
    (length,) = struct.unpack(">I", blob[8:12])
    meta = json.loads(blob[12 : 12 + length])
    for key, value in (("n", 1 << 20), ("r", 16), ("p", 4)):
        changed = json.dumps({**meta, key: value}, sort_keys=True, separators=(",", ":")).encode()
        forged = blob[:8] + struct.pack(">I", len(changed)) + changed + blob[12 + length :]
        with pytest.raises(mb.BackupError, match="key settings"):
            _decrypt(forged)
    assert (mb.SCRYPT_N, mb.SCRYPT_R, mb.SCRYPT_P) in mb.ACCEPTED_KDF


def test_verify_writes_nothing_and_checks_part_and_backup() -> None:
    blob = _encrypt(b"x" * 2500, part="s3-data.tar", backup_id="b7")
    header = mb.decrypt(io.BytesIO(blob), None, PASS)  # verify only
    assert header["part"] == "s3-data.tar" and header["backup"] == "b7"
    with pytest.raises(mb.BackupError, match="part"):
        _decrypt(blob, part="bina.dump")
    with pytest.raises(mb.BackupError, match="backup"):
        _decrypt(blob, backup_id="other")


def test_a_bad_chunk_late_in_the_file_is_caught_by_verify_before_any_output() -> None:
    data = os.urandom(5000)
    tampered = bytearray(_encrypt(data))
    tampered[-3] ^= 0xFF
    with pytest.raises(mb.BackupError):
        mb.decrypt(io.BytesIO(bytes(tampered)), None, PASS)


def test_cli_reads_the_passphrase_from_the_environment_only(tmp_path: Path) -> None:
    env = {**os.environ, "MANARA_BACKUP_PASSPHRASE": PASS}
    enc = subprocess.run(
        [sys.executable, str(SCRIPT), "encrypt", "--part", "env.local", "--backup-id", "b9"],
        input=b"KEY=value\n",
        capture_output=True,
        env=env,
        check=True,
    ).stdout
    assert b"value" not in enc
    dec = subprocess.run(
        [sys.executable, str(SCRIPT), "decrypt", "--part", "env.local", "--backup-id", "b9"],
        input=enc,
        capture_output=True,
        env=env,
        check=True,
    ).stdout
    assert dec == b"KEY=value\n"
    bad = subprocess.run(
        [sys.executable, str(SCRIPT), "verify", "--part", "env.local"],
        input=enc,
        capture_output=True,
        env={**os.environ, "MANARA_BACKUP_PASSPHRASE": "wrong"},
    )
    assert bad.returncode == 1 and b"passphrase" in bad.stderr
    missing = subprocess.run(
        [sys.executable, str(SCRIPT), "verify", "--part", "env.local"],
        input=enc,
        capture_output=True,
        env={k: v for k, v in os.environ.items() if k != "MANARA_BACKUP_PASSPHRASE"},
    )
    assert missing.returncode == 2
