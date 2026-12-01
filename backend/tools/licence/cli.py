"""Vendor tool: create signing keys, issue licence files, inspect them.

Deliberately independent of `app.config` and the database: it runs with no `.env`. It only
uses the licence format modules (`envelope`, `payload`, `catalogue`).
"""

import argparse
import base64
import binascii
import json
import os
import re
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
    load_pem_public_key,
)

from app.licensing import envelope
from app.licensing.catalogue import MODULES
from app.licensing.payload import parse_payload

_KEY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class ToolError(Exception):
    """A usage or validation error; the message is one line and never contains key material."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        raise ToolError(message.replace("\n", " "))


def _key_id(value: str) -> str:
    if not _KEY_ID.fullmatch(value):
        raise argparse.ArgumentTypeError(
            "key id must be 1-64 characters of letters, digits, '.', '_' or '-'"
        )
    return value


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(f"not a YYYY-MM-DD date: {value!r}") from exc


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ToolError(f"cannot read {path}") from exc


def _load_private(path: Path) -> Ed25519PrivateKey:
    try:
        key = load_pem_private_key(path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as exc:
        raise ToolError(f"cannot load a private key from {path}") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise ToolError("the private key must be an Ed25519 key")
    return key


def _load_public(path: Path) -> Ed25519PublicKey:
    try:
        key = load_pem_public_key(path.read_bytes())
    except (OSError, ValueError, TypeError) as exc:
        raise ToolError(f"cannot load a public key from {path}") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ToolError("the public key must be an Ed25519 key")
    return key


def _write_new(path: Path, data: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _keygen(args: argparse.Namespace) -> int:
    out: Path = args.out
    private_path = out / f"{args.key_id}-private.pem"
    public_path = out / f"{args.key_id}-public.pem"
    if private_path.exists() or public_path.exists():
        raise ToolError(f"{args.key_id} already exists in {out}; refusing to overwrite")
    out.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private_pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    public_pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    try:
        _write_new(private_path, private_pem, 0o600)
        _write_new(public_path, public_pem, 0o644)
    except FileExistsError as exc:
        raise ToolError(f"{args.key_id} already exists in {out}; refusing to overwrite") from exc
    print(f"wrote {private_path} (keep it offline) and {public_path}")
    return 0


def _parse_modules(spec: str, mode: str) -> list[str] | dict[str, int]:
    names: list[str] = []
    counts: dict[str, int] = {}
    for item in (part.strip() for part in spec.split(",")):
        name, sep, count_text = item.partition("=")
        if name not in MODULES:
            raise ToolError(f"unknown module {name!r}; known: {', '.join(MODULES)}")
        if name in counts or name in names:
            raise ToolError(f"module {name!r} listed twice")
        if mode == "pooled":
            if sep:
                raise ToolError("a pooled licence takes plain module names; use --seats")
            names.append(name)
        else:
            if not sep or not count_text.isdigit() or int(count_text) < 1:
                raise ToolError(f"per_module needs {name}=N with N >= 1")
            counts[name] = int(count_text)
    return names if mode == "pooled" else counts


def _issued_at(value: str | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(f"not an ISO timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ToolError("--issued-at needs a timezone, e.g. 2026-01-01T00:00:00+00:00")
    return parsed


def _issue(args: argparse.Namespace) -> int:
    modules = _parse_modules(args.modules, args.mode)
    if args.mode == "pooled" and args.seats is None:
        raise ToolError("a pooled licence needs --seats")
    if args.mode == "per_module" and args.seats is not None:
        raise ToolError("--seats applies to pooled licences only")
    try:
        tenant = uuid.UUID(args.tenant)
    except ValueError as exc:
        raise ToolError(f"not a tenant UUID: {args.tenant!r}") from exc
    payload: dict[str, Any] = {
        "licence_id": args.licence_id or str(uuid.uuid4()),
        "customer_name": args.customer,
        "tenant_id": str(tenant),
        "edition": args.edition,
        "seat_mode": args.mode,
        "modules": modules,
        "starts_on": _iso_date(args.starts).isoformat(),
        "ends_on": _iso_date(args.ends).isoformat(),
        "grace_days": args.grace_days,
        "issued_at": _issued_at(args.issued_at).isoformat(),
        "notes": args.notes,
    }
    if args.seats is not None:
        payload["seats"] = args.seats
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    try:
        parse_payload(raw)
    except envelope.LicenceFileError as exc:
        raise ToolError("the licence details are invalid (check seats, dates, grace days)") from exc
    text = envelope.encode(raw, args.key_id, _load_private(args.private_key))
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {args.out}")
    return 0


def _b64decode(text: str) -> bytes:
    try:
        return base64.b64decode(
            text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4), validate=True
        )
    except (binascii.Error, ValueError) as exc:
        raise ToolError("not a Project 3D AI licence file") from exc


def _inspect(args: argparse.Namespace) -> int:
    text = _read_text(args.file)
    lines = text.removeprefix("﻿").rstrip().splitlines()
    if len(lines) != 4 or not lines[1].startswith("key: ") or not lines[2].startswith("payload: "):
        raise ToolError("not a Project 3D AI licence file")
    key_id = lines[1].removeprefix("key: ")
    try:
        payload = json.loads(_b64decode(lines[2].removeprefix("payload: ")))
    except ValueError as exc:
        raise ToolError("not a Project 3D AI licence file") from exc
    status = "not checked"
    if args.public_key is not None:
        public = _load_public(args.public_key)
        try:
            envelope.decode(text, {key_id: public})
            status = "valid"
        except envelope.LicenceFileError:
            status = "invalid"
    print(f"key: {key_id}")
    print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    print(f"signature: {status}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="python -m tools.licence", description="Project 3D AI vendor licence tool"
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    keygen = sub.add_parser("keygen", help="generate an Ed25519 signing key pair")
    keygen.add_argument("--out", type=Path, required=True)
    keygen.add_argument("--key-id", type=_key_id, required=True)
    keygen.set_defaults(run=_keygen)

    issue = sub.add_parser("issue", help="sign a licence file")
    issue.add_argument("--private-key", type=Path, required=True)
    issue.add_argument("--key-id", type=_key_id, required=True)
    issue.add_argument("--tenant", required=True)
    issue.add_argument("--customer", required=True)
    issue.add_argument("--edition", choices=["saas", "on_premise"], required=True)
    issue.add_argument("--mode", choices=["pooled", "per_module"], required=True)
    issue.add_argument("--modules", required=True, help="notices_claims[=N],pmo[=N],...")
    issue.add_argument("--seats", type=int)
    issue.add_argument("--starts", required=True, help="YYYY-MM-DD")
    issue.add_argument("--ends", required=True, help="YYYY-MM-DD")
    issue.add_argument("--grace-days", type=int, default=30)
    issue.add_argument("--notes", default="")
    issue.add_argument("--issued-at", help="ISO timestamp with timezone (default: now, UTC)")
    issue.add_argument("--licence-id", help="default: a new UUID")
    issue.add_argument("--out", type=Path, help="default: stdout")
    issue.set_defaults(run=_issue)

    inspect = sub.add_parser("inspect", help="print a licence file's payload")
    inspect.add_argument("file", type=Path)
    inspect.add_argument("--public-key", type=Path)
    inspect.set_defaults(run=_inspect)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _build_parser().parse_args(argv)
        code: int = args.run(args)
        return code
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc.strerror or 'file error'}", file=sys.stderr)
        return 2
