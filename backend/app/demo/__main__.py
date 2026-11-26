"""``python -m app.demo seed|reset --users-json PATH [--force]``: the demo company.

Runs with the table owner's database URL (``BINA_DATABASE_OWNER_URL``) and the development
licence key file (``BINA_DEV_LICENCE_KEY_FILE``), in a one-off CLI container; the worker
container runs the jobs the seed queues, and the seed waits for each one. ``--users-json`` is the
file ``python -m app.platform demo-users`` writes (its schema: ``app.demo.seed``). Seat checks
read the Keycloak directory.

``seed`` refuses when the demo company already has projects; ``reset`` wipes its rows and files
and seeds the same tenant again. ``--force`` lets ``reset`` wipe while jobs are still queued or
running. Exit 0 when done, 1 when refused or failed (the reason on stderr), 2 for bad usage.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine

from app.config import OwnerUrlMissing, get_settings
from app.db import get_engine
from app.demo.seed import DemoUsers, SeedError, SeedReport, reset, seed
from app.demo.wipe import WipeRefused
from app.directory import KeycloakDirectory
from app.documents.storage import ObjectStore
from app.licensing.envelope import LicenceFileError
from app.platform.dev_licence import DevLicenceError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.demo", description="The demo company")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("seed", "seed the demo company (refused when it is seeded already)"),
        ("reset", "wipe the demo company's data and seed it again"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--users-json", type=Path, required=True)
        if name == "reset":
            command.add_argument(
                "--force", action="store_true", help="wipe even with jobs queued or running"
            )
    return parser


def _print(report: SeedReport) -> None:
    if report.wiped is not None:
        rows = sum(report.wiped.tables.values())
        print(f"wiped {rows} rows and {report.wiped.objects} files")
    print(f"demo company {report.tenant_id}")
    for key, project_id in report.projects.items():
        print(f"  project {key}: {project_id}")
    print(
        f"  {report.imports} imports, {report.duties_confirmed} duties, "
        f"{report.links_confirmed} links and {report.events_confirmed} events confirmed"
    )


async def run(command: str, users: DemoUsers, force: bool) -> SeedReport:
    settings = get_settings()
    owner = create_async_engine(settings.require_owner_url())
    store = ObjectStore.from_settings()
    directory = KeycloakDirectory.from_settings(settings)
    try:
        await store.ensure_bucket()
        if command == "reset":
            return await reset(owner, store, directory, users, force=force, settings=settings)
        return await seed(owner, store, directory, users, settings=settings)
    finally:
        await directory.aclose()
        await store.aclose()
        await owner.dispose()
        await get_engine().dispose()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        raw = args.users_json.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        print(f"error: cannot read {args.users_json}", file=sys.stderr)
        return 1
    try:
        users = DemoUsers.from_json(raw)
        report = asyncio.run(run(args.command, users, getattr(args, "force", False)))
    except WipeRefused as exc:
        print(f"error: {exc}; run reset --force to cancel them", file=sys.stderr)
        return 1
    except LicenceFileError as exc:
        print(f"error: the development licence was refused ({exc.code})", file=sys.stderr)
        return 1
    except (SeedError, DevLicenceError, OwnerUrlMissing) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
