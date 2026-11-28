"""``python -m app.platform``: the owner's CLI for companies, users, the owner and the demo users.

Commands::

    company create --name N --admin-email E [--country SA|AE|EG] [--seats 5] [--password-stdin]
    company user add --company N --email E --role R [--seat] [--password-stdin]
    company list
    company wipe --name N --confirm N [--force]
    company keycloak-cleanup --tenant ID
    owner create --email E [--password-stdin]
    demo-users [--out laptop/.state/demo-users.json] [--password-stdin]

It runs in a one-off CLI container with the table owner's database URL
(``BINA_DATABASE_OWNER_URL``), the ``manara-provisioning`` Keycloak client
(``BINA_PROVISIONING_CLIENT_SECRET``) and the development licence key file
(``BINA_DEV_LICENCE_KEY_FILE``). The api and worker never get any of them (rulings F14, F20).

Passwords are never arguments (``docker compose run`` argv shows in the process list and in shell
history, ruling F28): they are asked for twice at a prompt, or read from stdin with
``--password-stdin`` (one line; ``demo-users`` takes one line for all three users or one line
each, admin, planner, viewer). They are never printed. A company user's password is temporary
(changed at first sign-in); the owner's and the demo users' are not.

Every change is recorded in ``platform_events`` (subject: the tenant id). A wipe is recorded
(``company.wiped``, with its counts) as soon as its rows and files are gone, and each later step
as ``company.wipe_step``, ok or failed. A ``company create`` that fails part-way is undone step by
step, each step tried whatever happened to the one before, and recorded as
``company.create_rolled_back`` with what was and was not cleaned; Keycloak users it could not
delete are removed later with ``company keycloak-cleanup``. Exit 0 when done,
1 when refused or failed (the reason on stderr), 2 for bad usage.
"""

import argparse
import asyncio
import getpass
import json
import re
import shlex
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, NoReturn, TextIO

import httpx
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.auth import CurrentUser
from app.config import OwnerUrlMissing, Settings, get_settings
from app.db import get_engine, tenant_session
from app.demo.seed import DEMO_COMPANY, DEMO_COUNTRY, DemoUsers
from app.demo.wipe import WipeRefused, wipe_tenant
from app.directory import DirectoryUser
from app.documents.storage import ObjectStore
from app.licensing import seats
from app.licensing.cli import OPERATOR_ID
from app.licensing.envelope import LicenceFileError
from app.platform.dev_licence import DevLicenceError, install_dev_licence
from app.platform.events import record_platform_event_now
from app.platform.provisioning import KeycloakProvisioner, ProvisioningError, UserExistsError

ACTOR = "platform-cli"  # the platform log's actor for this CLI
COUNTRIES = ("SA", "AE", "EG")
COMPANY_ROLES = ("admin", "contracts_manager", "project_user", "viewer")
ADMIN_ROLES = frozenset({"admin", "contracts_manager"})
OWNER_ROLE = "platform_owner"
PLATFORM_COMPANY = "Platform"
PLATFORM_COUNTRY = "SA"
LICENCE_MODULES = ("notices_claims", "pmo")
LICENCE_DAYS = 365
DEFAULT_SEATS = 5
DEMO_USERS_FILE = Path("laptop/.state/demo-users.json")
MIN_PASSWORD = 8


class PlatformCliError(Exception):
    """The command is refused or cannot finish; the message is safe to show (no secret)."""


@dataclass
class Platform:
    """What every command works with."""

    owner: AsyncEngine
    store: ObjectStore
    keycloak: KeycloakProvisioner
    settings: Settings


# --- passwords ---------------------------------------------------------------------------


def _checked(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise PlatformCliError(f"A password needs at least {MIN_PASSWORD} characters.")
    return password


def read_password(label: str, *, from_stdin: bool, stdin: TextIO) -> str:
    """One password: a line of ``stdin``, or asked for twice at a prompt (never echoed)."""
    if from_stdin:
        return _checked(stdin.readline().rstrip("\r\n"))
    first = getpass.getpass(f"Password for {label}: ")
    if getpass.getpass(f"Password for {label} (again): ") != first:
        raise PlatformCliError("The two passwords do not match.")
    return _checked(first)


# --- tenants -----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Special:
    platform: uuid.UUID | None
    demo: uuid.UUID | None


async def _special(owner: AsyncEngine) -> _Special:
    async with owner.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select platform_tenant_id, demo_tenant_id from platform_settings where id = 1"
                )
            )
        ).one()
    return _Special(row.platform_tenant_id, row.demo_tenant_id)


async def _company(owner: AsyncEngine, name: str) -> uuid.UUID:
    """The id of the one company named exactly ``name``."""
    async with owner.connect() as conn:
        found = [
            i
            for (i,) in await conn.execute(
                text("select id from tenants where name = :n"), {"n": name}
            )
        ]
    if not found:
        raise PlatformCliError(f"No company is named {name!r}.")
    if len(found) > 1:
        raise PlatformCliError(f"{len(found)} companies are named {name!r}; rename one first.")
    return uuid.UUID(str(found[0]))


def keycloak_cleanup_command(tenant_id: uuid.UUID) -> str:
    """The command that deletes a removed company's leftover Keycloak users later."""
    return f"python -m app.platform company keycloak-cleanup --tenant {tenant_id}"


async def _delete_tenant_row(owner: AsyncEngine, tenant_id: uuid.UUID) -> None:
    async with owner.begin() as conn:
        await conn.execute(text("delete from tenants where id = :t"), {"t": tenant_id})


async def _wipe_rows(
    p: Platform, tenant_id: uuid.UUID, name: str, *, force: bool, reason: str
) -> dict[str, Any]:
    """``wipe_tenant``, recorded as ``company.wiped`` with its counts as soon as it commits."""
    summary = (await wipe_tenant(p.owner, p.store, tenant_id, force=force)).summary()
    await record_platform_event_now(
        p.owner,
        ACTOR,
        "company.wiped",
        str(tenant_id),
        {"name": name, "forced": force, "reason": reason, **summary},
    )
    return summary


async def _wipe_step(
    p: Platform, tenant_id: uuid.UUID, step: str, error: BaseException | None, **data: Any
) -> None:
    """A later wipe step, ok or failed (the error's class only: its text may hold a URL)."""
    detail: dict[str, Any] = {"step": step, "ok": error is None, **data}
    if error is not None:
        detail["error"] = type(error).__name__
    await record_platform_event_now(p.owner, ACTOR, "company.wipe_step", str(tenant_id), detail)


async def _roll_back_create(
    p: Platform, tenant_id: uuid.UUID, name: str, failed_step: str, original: BaseException
) -> None:
    """Undo a half-made company. Each step runs whatever happened to the steps before it; the
    cleanup failures become notes on ``original``, which the caller re-raises."""
    cleaned: list[str] = []
    not_cleaned: list[str] = []
    keycloak_users: int | None = None

    async def attempt(step: str, action: Any) -> Any:
        try:
            result = await action()
        except Exception as exc:
            not_cleaned.append(step)
            original.add_note(f"cleanup of {step} failed ({type(exc).__name__})")
            return None
        cleaned.append(step)
        return result

    await attempt(
        "rows_and_files",
        lambda: _wipe_rows(p, tenant_id, name, force=True, reason="create_rolled_back"),
    )
    keycloak_users = await attempt(
        "keycloak_users", lambda: p.keycloak.delete_tenant_users(tenant_id)
    )
    if "rows_and_files" in cleaned:
        await attempt("tenant_row", lambda: _delete_tenant_row(p.owner, tenant_id))
    else:  # keep the row: without it the company's rows would be orphans no command can find
        not_cleaned.append("tenant_row")
        original.add_note(
            "The company's rows were not wiped; once the database is reachable run: "
            f"python -m app.platform company wipe --name {shlex.quote(name)} "
            f"--confirm {shlex.quote(name)} --force"
        )
    if "keycloak_users" in not_cleaned:
        original.add_note(
            "Keycloak users of the company may remain; once Keycloak is reachable run: "
            + keycloak_cleanup_command(tenant_id)
        )
    try:
        await record_platform_event_now(
            p.owner,
            ACTOR,
            "company.create_rolled_back",
            str(tenant_id),
            {
                "name": name,
                "failed_step": failed_step,
                "error": type(original).__name__,
                "cleaned": cleaned,
                "not_cleaned": not_cleaned,
                "keycloak_users_deleted": keycloak_users,
            },
        )
    except Exception as exc:
        original.add_note(f"the rollback could not be recorded ({type(exc).__name__})")


class _OneUser:
    """The directory ``seats.assign`` checks against, holding the one user just made."""

    def __init__(self, user: DirectoryUser) -> None:
        self._user = user

    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        return [self._user]


async def _give_seat(tenant_id: uuid.UUID, user: DirectoryUser) -> None:
    operator = CurrentUser(
        user_id=OPERATOR_ID, tenant_id=tenant_id, email="", roles=frozenset({"admin"})
    )
    try:
        async with tenant_session(tenant_id) as session:
            await seats.assign(session, operator, _OneUser(user), user.user_id, "pooled")
    except seats.SeatError as exc:
        raise PlatformCliError(f"The user could not get a seat ({exc.code}).") from None


# --- commands ----------------------------------------------------------------------------


async def create_company(
    p: Platform, name: str, country: str, admin_email: str, password: str, seat_count: int
) -> uuid.UUID:
    """A tenant with a pooled dev licence for both modules, and its first admin (admin and
    contracts_manager, a temporary password, a seat). Undone again if any step fails."""
    name = name.strip()
    if not name:
        raise PlatformCliError("The company needs a name.")
    if seat_count < 1:
        raise PlatformCliError("A company needs at least one seat.")
    # Reach Keycloak before writing anything: a taken email or an unreachable Keycloak then
    # leaves no tenant behind.
    if await p.keycloak.find_by_email(admin_email) is not None:
        raise UserExistsError(admin_email)
    async with p.owner.begin() as conn:
        taken = await conn.scalar(
            text("select exists (select 1 from tenants where lower(name) = lower(:n))"), {"n": name}
        )
        if taken:
            raise PlatformCliError(f"A company named {name!r} exists already.")
        tenant_id = uuid.UUID(
            str(
                await conn.scalar(
                    text("insert into tenants (name, country) values (:n, :c) returning id"),
                    {"n": name, "c": country},
                )
            )
        )
    step = "keycloak_user"
    try:
        user_id = await p.keycloak.create_user(
            email=admin_email,
            password=password,
            temporary=True,
            tenant_id=tenant_id,
            roles=ADMIN_ROLES,
        )
        step = "licence"
        accepted = await install_dev_licence(
            tenant_id, name, seat_count, LICENCE_MODULES, LICENCE_DAYS, settings=p.settings
        )
        step = "seat"
        await _give_seat(tenant_id, DirectoryUser(user_id, admin_email, admin_email, ADMIN_ROLES))
        step = "event"
        await record_platform_event_now(
            p.owner,
            ACTOR,
            "company.created",
            str(tenant_id),
            {
                "name": name,
                "country": country,
                "seats": seat_count,
                "modules": list(LICENCE_MODULES),
                "licence_id": accepted.payload.licence_id,
                "licence_ends_on": accepted.payload.ends_on.isoformat(),
                "admin_user_id": user_id,
            },
        )
    except BaseException as exc:
        await _roll_back_create(p, tenant_id, name, step, exc)  # nothing half-made is left
        raise
    print(f"Company {name}: tenant {tenant_id}")
    print(f"  admin {admin_email} ({user_id}), temporary password, seat given")
    print(f"  development licence {accepted.payload.licence_id} to {accepted.payload.ends_on}")
    return tenant_id


async def add_user(
    p: Platform, company: str, email: str, role: str, password: str, seat: bool
) -> str:
    """A user of ``company`` with ``role`` and a temporary password, and a seat if asked."""
    tenant_id = await _company(p.owner, company)
    if tenant_id == (await _special(p.owner)).platform:
        raise PlatformCliError("The Platform tenant takes no company users; use owner create.")
    user_id = await p.keycloak.create_user(
        email=email, password=password, temporary=True, tenant_id=tenant_id, roles=[role]
    )
    try:
        if seat:
            await _give_seat(tenant_id, DirectoryUser(user_id, email, email, frozenset({role})))
        await record_platform_event_now(
            p.owner,
            ACTOR,
            "company.user_added",
            str(tenant_id),
            {"user_id": user_id, "role": role, "seat": seat},
        )
    except BaseException:
        await p.keycloak.delete_user(user_id)
        raise
    print(
        f"User {email} ({user_id}) added to {company} as {role}" + (" with a seat" if seat else "")
    )
    return user_id


@dataclass(frozen=True)
class CompanyRow:
    name: str
    tenant_id: uuid.UUID
    users: int
    projects: int
    licence_ends_on: date | None
    label: str  # "platform", "demo" or ""


async def list_companies(p: Platform) -> list[CompanyRow]:
    special = await _special(p.owner)
    async with p.owner.connect() as conn:
        tenants = (await conn.execute(text("select id, name from tenants order by name, id"))).all()
    rows = []
    for tenant in tenants:
        async with p.owner.begin() as conn:  # tenant tables force row-level security
            await conn.execute(
                text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant.id)}
            )
            counts = (
                await conn.execute(
                    text(
                        "select (select count(*) from projects where tenant_id = :t) as projects, "
                        "(select max(ends_on) from licences where tenant_id = :t) as ends_on"
                    ),
                    {"t": tenant.id},
                )
            ).one()
        label = {special.platform: "platform", special.demo: "demo"}.get(tenant.id, "")
        rows.append(
            CompanyRow(
                name=tenant.name,
                tenant_id=tenant.id,
                users=len(await p.keycloak.tenant_users(tenant.id)),
                projects=int(counts.projects),
                licence_ends_on=counts.ends_on,
                label=label,
            )
        )
    for row in rows:
        ends = f"licence to {row.licence_ends_on}" if row.licence_ends_on else "no licence"
        tag = f" [{row.label}]" if row.label else ""
        print(
            f"{row.name}{tag}  {row.tenant_id}  {row.users} users  {row.projects} projects  {ends}"
        )
    return rows


async def wipe_company(p: Platform, name: str, confirm: str, force: bool) -> None:
    """Delete a company: its rows and files, its Keycloak users and its tenant row."""
    if confirm != name:
        raise PlatformCliError("--confirm must repeat the company name exactly; nothing was wiped.")
    tenant_id = await _company(p.owner, name)
    special = await _special(p.owner)
    if tenant_id == special.platform:
        raise PlatformCliError("The Platform tenant holds the owner's account; it is never wiped.")
    if tenant_id == special.demo:
        raise PlatformCliError("That is the demo company; use python -m app.demo reset instead.")
    # Each step is in the platform log as soon as it is done (or has failed). A step that fails
    # stops the wipe with the tenant row kept, so the same command finishes it later.
    summary = await _wipe_rows(p, tenant_id, name, force=force, reason="company_wipe")
    try:
        users = await p.keycloak.delete_tenant_users(tenant_id)
    except Exception as exc:
        await _wipe_step(p, tenant_id, "keycloak_users", exc)
        exc.add_note("The rows and files are wiped; run the same wipe again to finish it.")
        raise
    await _wipe_step(p, tenant_id, "keycloak_users", None, deleted=users)
    try:
        await _delete_tenant_row(p.owner, tenant_id)
    except Exception as exc:
        await _wipe_step(p, tenant_id, "tenant_row", exc)
        raise
    await _wipe_step(p, tenant_id, "tenant_row", None)
    print(
        f"Company {name} ({tenant_id}) wiped: {summary['rows']} rows, {summary['objects']} files, "
        f"{users} Keycloak users"
    )


async def keycloak_cleanup(p: Platform, tenant_id: uuid.UUID) -> int:
    """Delete the Keycloak users of a company whose tenant row is gone already (what a rolled
    back ``company create`` may leave when Keycloak was unreachable)."""
    async with p.owner.connect() as conn:
        exists = await conn.scalar(
            text("select exists (select 1 from tenants where id = :t)"), {"t": tenant_id}
        )
    if exists:
        raise PlatformCliError("That company still exists; use company wipe instead.")
    users = await p.keycloak.delete_tenant_users(tenant_id)
    await _wipe_step(p, tenant_id, "keycloak_users", None, deleted=users, reason="cleanup")
    print(f"Deleted {users} Keycloak users of the removed company {tenant_id}")
    return users


async def _platform_tenant(owner: AsyncEngine) -> uuid.UUID:
    """The Platform tenant, made (and stored in ``platform_settings``) when there is none."""
    async with owner.begin() as conn:
        stored = await conn.scalar(
            text("select platform_tenant_id from platform_settings where id = 1 for update")
        )
        if stored is not None:
            return uuid.UUID(str(stored))
        tenant_id = await conn.scalar(
            text("insert into tenants (name, country) values (:n, :c) returning id"),
            {"n": PLATFORM_COMPANY, "c": PLATFORM_COUNTRY},
        )
        await conn.execute(
            text(
                "update platform_settings set platform_tenant_id = :t, updated_by = :u, "
                "updated_at = now() where id = 1"
            ),
            {"t": tenant_id, "u": ACTOR},
        )
    return uuid.UUID(str(tenant_id))


def _realm_default(role: str) -> bool:
    """Keycloak's own roles every user holds (no Manara rights)."""
    return role.startswith("default-roles-") or role in ("offline_access", "uma_authorization")


async def _keep_only_owner_role(p: Platform, tenant_id: uuid.UUID, user_id: str) -> None:
    """An existing owner holds ``platform_owner`` and nothing else of ours: any other realm role
    (a company role given in the Keycloak console, say) is removed, and the change recorded."""
    held = await p.keycloak.realm_roles(user_id)
    extra = sorted(r for r in held if r != OWNER_ROLE and not _realm_default(r))
    missing = [] if OWNER_ROLE in held else [OWNER_ROLE]
    if not extra and not missing:
        return
    await p.keycloak.remove_roles(user_id, extra)
    await p.keycloak.grant_roles(user_id, missing)
    await record_platform_event_now(
        p.owner,
        ACTOR,
        "owner.roles_corrected",
        str(tenant_id),
        {"user_id": user_id, "removed": extra, "added": missing},
    )
    print(f"  roles corrected: removed {extra or 'none'}, added {missing or 'none'}")


async def create_owner(p: Platform, email: str, password: str) -> str:
    """The owner's account: in the Platform tenant, holding only ``platform_owner`` (no company
    role, no seat, no licence), with a password that is not temporary. An owner that exists
    already is left as it is."""
    tenant_id = await _platform_tenant(p.owner)
    existing = await p.keycloak.find_by_email(email)
    if existing is not None:
        if existing.tenant_ids != (str(tenant_id),):
            raise PlatformCliError(f"{email} is a user of another company; use another email.")
        await _keep_only_owner_role(p, tenant_id, existing.user_id)
        print(f"Owner {email} ({existing.user_id}) exists already; its password was not changed.")
        return existing.user_id
    user_id = await p.keycloak.create_user(
        email=email, password=password, temporary=False, tenant_id=tenant_id, roles=[OWNER_ROLE]
    )
    await record_platform_event_now(
        p.owner, ACTOR, "owner.created", str(tenant_id), {"user_id": user_id}
    )
    print(f"Owner {email} ({user_id}) created in the Platform tenant {tenant_id}")
    return user_id


async def _demo_tenant(owner: AsyncEngine) -> uuid.UUID:
    """The demo company's tenant, made with the demo name (and stored) when there is none."""
    async with owner.begin() as conn:
        stored = await conn.scalar(
            text("select demo_tenant_id from platform_settings where id = 1 for update")
        )
        if stored is not None:
            return uuid.UUID(str(stored))
        tenant_id = await conn.scalar(
            text("insert into tenants (name, country) values (:n, :c) returning id"),
            {"n": DEMO_COMPANY, "c": DEMO_COUNTRY},
        )
        await conn.execute(
            text(
                "update platform_settings set demo_tenant_id = :t, updated_by = :u, "
                "updated_at = now() where id = 1"
            ),
            {"t": tenant_id, "u": ACTOR},
        )
    return uuid.UUID(str(tenant_id))


# The demo users as the seed expects them (their emails, names and roles: spec 12.1).
DEMO_ACCOUNTS: tuple[tuple[str, DirectoryUser], ...] = tuple(
    zip(
        ("admin", "planner", "viewer"),
        DemoUsers(admin="admin", planner="planner", viewer="viewer").directory_users(),
        strict=True,
    )
)


async def create_demo_users(p: Platform, passwords: Sequence[str], out: Path) -> DemoUsers:
    """The three demo users in the demo tenant (made when there is none), and the users file
    the demo seed reads (``--users-json``). Users that exist already in the demo tenant are
    kept as they are, password included."""
    tenant_id = await _demo_tenant(p.owner)
    ids: dict[str, str] = {}
    made = []
    for (key, account), password in zip(DEMO_ACCOUNTS, passwords, strict=True):
        existing = await p.keycloak.find_by_email(account.email)
        if existing is not None:
            if existing.tenant_ids != (str(tenant_id),):
                raise PlatformCliError(
                    f"{account.email} is a user of another company; remove it from Keycloak first."
                )
            ids[key] = existing.user_id
            continue
        first, _, last = account.name.partition(" ")
        ids[key] = await p.keycloak.create_user(
            email=account.email,
            password=password,
            temporary=False,
            tenant_id=tenant_id,
            roles=account.roles,
            first_name=first,
            last_name=last,
        )
        made.append(ids[key])
    users = DemoUsers(ids["admin"], ids["planner"], ids["viewer"], tenant_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "tenant_id": str(tenant_id),
                "admin": users.admin,
                "planner": users.planner,
                "viewer": users.viewer,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    if made:
        await record_platform_event_now(
            p.owner, ACTOR, "demo.users_created", str(tenant_id), {"user_ids": made}
        )
    print(f"Demo users in {DEMO_COMPANY} ({tenant_id}): {len(made)} made, {3 - len(made)} kept")
    if len(made) < 3:
        print(
            "  kept users keep their passwords (the ones given were not used); to change one, "
            "delete that user in Keycloak and run demo-users again"
        )
    print(f"  users file {out}")
    return users


# --- command line ------------------------------------------------------------------------


class _SafeParser(argparse.ArgumentParser):
    """No abbreviated options (``--password`` must not match ``--password-stdin``), and usage
    errors that never repeat what was typed: a password given as an argument is not echoed."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {safe_usage_error(message)}\n")


_NEVER_ARGUMENTS = "passwords are never arguments, use a prompt or --password-stdin"
_OPTION = re.compile(r"argument (-{1,2}[A-Za-z0-9][A-Za-z0-9-]*)")


def safe_usage_error(message: str) -> str:
    """argparse's message with no argument value in it: only messages that name options and
    nothing typed are kept; anything else becomes a fixed text naming at most the option."""
    if message.startswith("the following arguments are required: "):
        return message  # option names only
    option = _OPTION.match(message)
    if option is not None:
        return f"argument {option.group(1)}: not accepted (value not shown); {_NEVER_ARGUMENTS}"
    return f"arguments not accepted (not shown); {_NEVER_ARGUMENTS}"


def parser() -> argparse.ArgumentParser:
    root = _SafeParser(
        prog="python -m app.platform", description="Companies, users, the owner and the demo users"
    )
    commands = root.add_subparsers(dest="command", required=True)

    company = commands.add_parser("company", help="companies and their users")
    company_cmds = company.add_subparsers(dest="company_command", required=True)
    create = company_cmds.add_parser("create", help="create a company and its first admin")
    create.add_argument("--name", required=True)
    create.add_argument("--admin-email", required=True)
    create.add_argument("--country", choices=COUNTRIES, default="SA")
    create.add_argument("--seats", type=int, default=DEFAULT_SEATS)
    create.add_argument("--password-stdin", action="store_true")
    user = company_cmds.add_parser("user", help="a company's users")
    user_cmds = user.add_subparsers(dest="user_command", required=True)
    add = user_cmds.add_parser("add", help="add a user to a company")
    add.add_argument("--company", required=True)
    add.add_argument("--email", required=True)
    add.add_argument("--role", required=True, choices=COMPANY_ROLES)
    add.add_argument("--seat", action="store_true", help="give the user a seat")
    add.add_argument("--password-stdin", action="store_true")
    company_cmds.add_parser("list", help="list companies")
    wipe = company_cmds.add_parser("wipe", help="delete a company, its data and its users")
    wipe.add_argument("--name", required=True)
    wipe.add_argument("--confirm", required=True, help="the company name again, exactly")
    wipe.add_argument("--force", action="store_true", help="wipe even with jobs queued or running")
    cleanup = company_cmds.add_parser(
        "keycloak-cleanup", help="delete a removed company's leftover Keycloak users"
    )
    cleanup.add_argument("--tenant", required=True, type=uuid.UUID)

    owner = commands.add_parser("owner", help="the platform owner's account")
    owner_cmds = owner.add_subparsers(dest="owner_command", required=True)
    owner_create = owner_cmds.add_parser("create", help="create the owner's account")
    owner_create.add_argument("--email", required=True)
    owner_create.add_argument("--password-stdin", action="store_true")

    demo = commands.add_parser("demo-users", help="create the demo users and the users file")
    demo.add_argument("--out", type=Path, default=DEMO_USERS_FILE)
    demo.add_argument("--password-stdin", action="store_true")
    return root


def _demo_passwords(from_stdin: bool, stdin: TextIO) -> list[str]:
    if not from_stdin:
        return [
            read_password(account.email, from_stdin=False, stdin=stdin)
            for _, account in DEMO_ACCOUNTS
        ]
    lines = [line.rstrip("\r\n") for line in stdin.read().splitlines() if line.strip()]
    if len(lines) not in (1, 3):
        raise PlatformCliError("Give one password line for all three demo users, or three lines.")
    return [_checked(pw) for pw in (lines * 3 if len(lines) == 1 else lines)]


async def _dispatch(p: Platform, args: argparse.Namespace, stdin: TextIO) -> None:
    if args.command == "company":
        if args.company_command == "create":
            password = read_password(args.admin_email, from_stdin=args.password_stdin, stdin=stdin)
            await create_company(p, args.name, args.country, args.admin_email, password, args.seats)
        elif args.company_command == "user":
            password = read_password(args.email, from_stdin=args.password_stdin, stdin=stdin)
            await add_user(p, args.company, args.email, args.role, password, args.seat)
        elif args.company_command == "list":
            await list_companies(p)
        elif args.company_command == "keycloak-cleanup":
            await keycloak_cleanup(p, args.tenant)
        else:
            await wipe_company(p, args.name, args.confirm, args.force)
    elif args.command == "owner":
        password = read_password(args.email, from_stdin=args.password_stdin, stdin=stdin)
        await create_owner(p, args.email, password)
    else:
        await create_demo_users(p, _demo_passwords(args.password_stdin, stdin), args.out)


def _fail(message: str, exc: BaseException) -> None:
    """The error and its notes (what a rollback or a part-done wipe left, and what to run)."""
    print(f"error: {message}", file=sys.stderr)
    for note in getattr(exc, "__notes__", ()):
        print(f"  {note}", file=sys.stderr)


async def run(
    argv: Sequence[str],
    *,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    store: ObjectStore | None = None,
    stdin: TextIO | None = None,
) -> int:
    """Run one command; return the exit code. ``transport`` and ``store`` are for tests."""
    try:
        args = parser().parse_args(list(argv))
    except SystemExit as exc:
        return int(exc.code or 0)
    settings = settings or get_settings()
    try:
        owner = create_async_engine(settings.require_owner_url())
    except OwnerUrlMissing as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    own_store = store is None
    object_store = store or ObjectStore.from_settings()
    keycloak = KeycloakProvisioner.from_settings(settings, transport=transport)
    platform = Platform(owner=owner, store=object_store, keycloak=keycloak, settings=settings)
    try:
        await _dispatch(platform, args, stdin or sys.stdin)
    except WipeRefused as exc:
        _fail(f"{exc}; wipe with --force to cancel them", exc)
        return 1
    except LicenceFileError as exc:
        _fail(f"the development licence was refused ({exc.code})", exc)
        return 1
    except (PlatformCliError, ProvisioningError, DevLicenceError) as exc:
        _fail(str(exc), exc)
        return 1
    except SQLAlchemyError as exc:
        _fail(f"database error ({type(exc).__name__})", exc)
        return 1
    finally:
        await keycloak.aclose()
        if own_store:
            await object_store.aclose()
        await owner.dispose()
        await get_engine().dispose()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(sys.argv[1:] if argv is None else argv))
