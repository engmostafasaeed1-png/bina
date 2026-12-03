"""Authenticated, streaming encryption of laptop backups (run by backup.sh and restore.sh).

    python3 manara_backup.py encrypt --part NAME --backup-id ID   < plain  > encrypted
    python3 manara_backup.py decrypt --part NAME [--backup-id ID] < encrypted > plain
    python3 manara_backup.py verify  --part NAME [--backup-id ID] < encrypted   (prints the id)

The passphrase comes from the environment (MANARA_BACKUP_PASSPHRASE), never from argv.

Format (version 1):
    "MANARABK" | header length (4 bytes, big-endian) | header (JSON: version, scrypt n/r/p,
    random salt, chunk size, part name, backup id)
    then chunks: final flag (1 byte) | ciphertext length (4 bytes) | nonce (12) | ciphertext+tag

The key is scrypt(passphrase, salt). Each chunk is AES-256-GCM with a random nonce; its
additional data is magic + header + chunk index + final flag, so a changed header, a swapped,
reordered, dropped or added chunk, or a file of another part or backup is refused. ``verify``
reads the whole file and writes nothing; restore.sh verifies every part before it changes
anything. Decrypt by hand with the same command (the script needs only `cryptography`).
"""

import argparse
import base64
import json
import os
import struct
import sys
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"MANARABK"
VERSION = 1
CHUNK_SIZE = 1 << 20  # 1 MiB of plaintext per chunk
SCRYPT_N, SCRYPT_R, SCRYPT_P = 1 << 15, 8, 1  # about 32 MiB of memory per derivation
# The only (n, r, p) a header may name: what this tool writes. The header is read before it can
# be authenticated, so looser bounds would let a changed file make restore derive a key in GiBs.
ACCEPTED_KDF = frozenset({(SCRYPT_N, SCRYPT_R, SCRYPT_P)})
MAX_HEADER = 4096
PASSPHRASE_ENV = "MANARA_BACKUP_PASSPHRASE"
_TAG = 16
_NONCE = 12


class BackupError(Exception):
    """The file is not a valid backup part for this passphrase (message safe to print)."""


def _key(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))


def _aad(header: bytes, index: int, final: bool) -> bytes:
    return MAGIC + header + struct.pack(">QB", index, 1 if final else 0)


def _read(stream: BinaryIO, size: int) -> bytes:
    """Up to ``size`` bytes; shorter only at the end of the stream."""
    parts = []
    while size > 0:
        block = stream.read(size)
        if not block:
            break
        parts.append(block)
        size -= len(block)
    return b"".join(parts)


def encrypt(
    src: BinaryIO,
    dst: BinaryIO,
    passphrase: str,
    part: str,
    backup_id: str,
    *,
    chunk_size: int = CHUNK_SIZE,
    n: int = SCRYPT_N,
) -> None:
    if not passphrase:
        raise BackupError("no passphrase given")
    salt = os.urandom(16)
    meta = {
        "v": VERSION,
        "kdf": "scrypt",
        "n": n,
        "r": SCRYPT_R,
        "p": SCRYPT_P,
        "salt": base64.b64encode(salt).decode("ascii"),
        "chunk": chunk_size,
        "part": part,
        "backup": backup_id,
    }
    header = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
    dst.write(MAGIC + struct.pack(">I", len(header)) + header)
    aes = AESGCM(_key(passphrase, salt, n, SCRYPT_R, SCRYPT_P))
    index = 0
    current = _read(src, chunk_size)
    while True:
        following = _read(src, chunk_size) if len(current) == chunk_size else b""
        final = not following
        nonce = os.urandom(_NONCE)
        sealed = aes.encrypt(nonce, current, _aad(header, index, final))
        dst.write(struct.pack(">BI", 1 if final else 0, len(sealed)) + nonce + sealed)
        if final:
            break
        current = following
        index += 1
    dst.flush()


def _header(src: BinaryIO) -> tuple[bytes, dict[str, object]]:
    if _read(src, len(MAGIC)) != MAGIC:
        raise BackupError("not a Project 3D AI backup file")
    raw_length = _read(src, 4)
    if len(raw_length) != 4:
        raise BackupError("the backup file is truncated")
    (length,) = struct.unpack(">I", raw_length)
    if not 0 < length <= MAX_HEADER:
        raise BackupError("the backup file header is damaged")
    header = _read(src, length)
    try:
        meta = json.loads(header.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BackupError("the backup file header is damaged") from None
    if not isinstance(meta, dict) or meta.get("v") != VERSION or meta.get("kdf") != "scrypt":
        raise BackupError("unsupported backup format")
    return header, meta


def decrypt(
    src: BinaryIO,
    dst: BinaryIO | None,
    passphrase: str,
    *,
    part: str | None = None,
    backup_id: str | None = None,
) -> dict[str, object]:
    """Decrypt into ``dst`` (``None``: verify only, write nothing); return the header.

    Each chunk is authenticated before its plaintext is written."""
    if not passphrase:
        raise BackupError("no passphrase given")
    header, meta = _header(src)
    try:
        n, r, p = int(meta["n"]), int(meta["r"]), int(meta["p"])  # type: ignore[call-overload]
        chunk = int(meta["chunk"])  # type: ignore[call-overload]
        salt = base64.b64decode(str(meta["salt"]), validate=True)
    except (KeyError, TypeError, ValueError):
        raise BackupError("the backup file header is damaged") from None
    if (n, r, p) not in ACCEPTED_KDF:
        raise BackupError("the backup file header names key settings this tool never writes")
    if not 1 <= chunk <= 1 << 24:
        raise BackupError("the backup file header is damaged")
    if part is not None and meta.get("part") != part:
        raise BackupError(f"this file is not the {part} part of the backup")
    if backup_id is not None and meta.get("backup") != backup_id:
        raise BackupError("this file belongs to another backup")
    aes = AESGCM(_key(passphrase, salt, n, r, p))
    index = 0
    while True:
        prefix = _read(src, 5)
        if len(prefix) != 5:
            raise BackupError("the backup file is truncated")
        flag, length = struct.unpack(">BI", prefix)
        if flag not in (0, 1) or not _TAG <= length <= chunk + _TAG:
            raise BackupError("the backup file is damaged")
        nonce = _read(src, _NONCE)
        sealed = _read(src, length)
        if len(nonce) != _NONCE or len(sealed) != length:
            raise BackupError("the backup file is truncated")
        try:
            plain = aes.decrypt(nonce, sealed, _aad(header, index, flag == 1))
        except InvalidTag:
            if index == 0:
                raise BackupError("wrong passphrase, or the backup file was changed") from None
            raise BackupError("the backup file was changed or damaged") from None
        if dst is not None:
            dst.write(plain)
        if flag == 1:
            if src.read(1):
                raise BackupError("the backup file has data after its end")
            break
        index += 1
    if dst is not None:
        dst.flush()
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manara_backup.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("encrypt", "decrypt", "verify"):
        command = sub.add_parser(name)
        command.add_argument("--part", required=True)
        command.add_argument("--backup-id", required=(name == "encrypt"))
    args = parser.parse_args(argv)
    passphrase = os.environ.get(PASSPHRASE_ENV, "")
    if not passphrase:
        print(f"error: {PASSPHRASE_ENV} is not set", file=sys.stderr)
        return 2
    try:
        if args.command == "encrypt":
            encrypt(sys.stdin.buffer, sys.stdout.buffer, passphrase, args.part, args.backup_id)
        else:
            out = sys.stdout.buffer if args.command == "decrypt" else None
            meta = decrypt(
                sys.stdin.buffer, out, passphrase, part=args.part, backup_id=args.backup_id
            )
            if args.command == "verify":
                print(meta.get("backup"))
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
