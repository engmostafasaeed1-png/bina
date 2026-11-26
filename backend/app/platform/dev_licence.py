"""Development licences for the laptop's companies (spec section 13, ruling F10).

``issue_dev_licence`` signs a licence with the committed development key, the way the vendor
tool (``tools/licence``) does, with edition ``saas``. It runs only in a dev build, which is the
only build that trusts that key. The private key is never under ``app/``: it is read from the
file ``BINA_DEV_LICENCE_KEY_FILE`` names, which the run kit mounts read-only into the one-off CLI
containers only (from ``backend/tests/fixtures/licence-dev-keys/``).

``install_dev_licence`` issues one and stores it with the licensing CLI's ``upload``.
"""

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from app.config import Settings, get_settings
from app.licensing import cli, envelope, keys
from app.licensing.catalogue import MODULES
from app.licensing.payload import parse_payload
from app.licensing.store import AcceptedLicence

GRACE_DAYS = 30


class DevLicenceError(Exception):
    """A development licence cannot be issued; the message never holds key material."""


def _private_key(settings: Settings) -> Ed25519PrivateKey:
    path = settings.dev_licence_key_file.strip()
    if not path:
        raise DevLicenceError(
            "BINA_DEV_LICENCE_KEY_FILE is not set: it names the development signing key file."
        )
    try:
        key = load_pem_private_key(Path(path).read_bytes(), password=None)
    except (OSError, ValueError, TypeError):
        raise DevLicenceError("The development signing key file cannot be read.") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise DevLicenceError("The development signing key must be an Ed25519 key.")
    return key


def dev_key_id() -> str:
    """The id of the development key this build trusts (asked of ``keys``, so its literal stays
    in the one file the release build deletes)."""
    found = [key_id for key_id in keys.trusted_keys() if keys.is_dev_key(key_id)]
    if len(found) != 1:
        raise DevLicenceError("This build trusts no development licence key.")
    return found[0]


def issue_dev_licence(
    tenant_id: uuid.UUID,
    customer: str,
    seats: int,
    modules: Sequence[str],
    days: int,
    *,
    settings: Settings | None = None,
    today: date | None = None,
) -> str:
    """A signed pooled development licence file for ``tenant_id``: ``seats`` seats in
    ``modules``, from ``today`` for ``days`` days. Refused outside a dev build."""
    if not keys.is_dev_build():
        raise DevLicenceError("Development licences can only be issued by a dev build.")
    unknown = sorted(set(modules) - set(MODULES))
    if unknown:
        raise DevLicenceError(f"Unknown modules: {', '.join(unknown)}.")
    start = today or date.today()
    issued = datetime.now(UTC)
    payload: dict[str, Any] = {
        "licence_id": f"DEV-{uuid.uuid4()}",
        "customer_name": customer,
        "tenant_id": str(tenant_id),
        "edition": "saas",
        "seat_mode": "pooled",
        "seats": seats,
        "modules": list(modules),
        "starts_on": start.isoformat(),
        "ends_on": (start + timedelta(days=days)).isoformat(),
        "grace_days": GRACE_DAYS,
        "issued_at": issued.isoformat(),
        "notes": "Development licence (laptop demo and proof of concept)",
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    try:
        parse_payload(raw)
    except envelope.LicenceFileError:
        raise DevLicenceError("The licence details are invalid (check seats and days).") from None
    return envelope.encode(raw, dev_key_id(), _private_key(settings or get_settings()))


async def install_dev_licence(
    tenant_id: uuid.UUID,
    customer: str,
    seats: int,
    modules: Sequence[str],
    days: int,
    *,
    settings: Settings | None = None,
) -> AcceptedLicence:
    """Issue a development licence and store it for the tenant, as the operator CLI does."""
    settings = settings or get_settings()
    text = issue_dev_licence(tenant_id, customer, seats, modules, days, settings=settings)
    return await cli.upload(settings, tenant_id, text)
