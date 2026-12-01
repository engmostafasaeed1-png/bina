"""Helpers shared by migrations. Import in a migration with ``from helpers import ...``."""

from collections.abc import Callable
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from alembic import context, op

_TENANT_EXPR = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def tenant_rls_statements(table: str) -> list[str]:
    """SQL that isolates ``table`` (which needs a ``tenant_id uuid not null`` column) by tenant.

    The ``missing_ok`` form plus ``nullif`` makes an unset or reset tenant match no rows instead
    of raising (an emptied transaction-local setting reads back as ``''``).
    """
    return [
        f"alter table {table} enable row level security",
        f"alter table {table} force row level security",
        f"drop policy if exists tenant_isolation on {table}",
        f"create policy tenant_isolation on {table} "
        f"using (tenant_id = {_TENANT_EXPR}) with check (tenant_id = {_TENANT_EXPR})",
    ]


def enable_tenant_rls(table: str) -> None:
    for statement in tenant_rls_statements(table):
        op.execute(statement)


# --- pgvector on self-hosted and managed PostgreSQL ------------------------------------------

INSUFFICIENT_PRIVILEGE = "42501"


class VectorExtensionUnavailable(RuntimeError):
    """The ``vector`` extension is missing and this role cannot enable it."""


def is_insufficient_privilege(exc: BaseException) -> bool:
    """Whether ``exc`` is PostgreSQL's ``insufficient_privilege`` (SQLSTATE 42501)."""
    orig = exc.orig if isinstance(exc, DBAPIError) else exc
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return code == INSUFFICIENT_PRIVILEGE


def enable_vector_extension(
    *,
    installed: Callable[[], bool],
    create: Callable[[], None],
    has_control_extension: Callable[[], bool],
    control_extension: Callable[[], None],
) -> Literal["present", "created", "control_extension"]:
    """Make sure the ``vector`` extension exists, on a server with or without a superuser.

    1. Already installed: nothing to do.
    2. Else ``CREATE EXTENSION`` (a superuser, or a role the server lets create it).
    3. If that is refused for lack of privilege and the server offers ``control_extension``
       (Huawei Cloud RDS for PostgreSQL), enable it through that function.
    Any other failure is raised as it is; a refusal with no way around it raises
    ``VectorExtensionUnavailable`` with what the operator must do.
    """
    if installed():
        return "present"
    try:
        create()
    except Exception as exc:
        if not is_insufficient_privilege(exc):
            raise
    else:
        return "created"
    if not has_control_extension():
        raise VectorExtensionUnavailable(
            "The pgvector extension 'vector' is not installed and the migration role may not "
            "create it. Enable it as the database administrator (CREATE EXTENSION vector; on "
            "Huawei Cloud RDS: SELECT control_extension('create', 'vector');), then rerun."
        )
    control_extension()
    if not installed():
        raise VectorExtensionUnavailable(
            "control_extension('create', 'vector') ran but the 'vector' extension is still "
            "missing: enable pgvector for this database in the cloud console, then rerun."
        )
    return "control_extension"


def ensure_vector_extension() -> None:
    """``enable_vector_extension`` against the migration's connection.

    ``CREATE EXTENSION`` runs inside a savepoint, so a refusal leaves the migration's
    transaction usable. Offline (``--sql``) the plain ``create extension if not exists`` is
    emitted, as before.
    """
    if context.is_offline_mode():
        op.execute("create extension if not exists vector")
        return
    bind = op.get_bind()

    def installed() -> bool:
        found = bind.execute(text("select 1 from pg_extension where extname = 'vector'"))
        return found.first() is not None

    def create() -> None:
        with bind.begin_nested():
            bind.execute(text("create extension if not exists vector"))

    def has_control_extension() -> bool:
        found = bind.execute(text("select 1 from pg_proc where proname = 'control_extension'"))
        return found.first() is not None

    def control_extension() -> None:
        bind.execute(text("select control_extension('create', 'vector')"))

    enable_vector_extension(
        installed=installed,
        create=create,
        has_control_extension=has_control_extension,
        control_extension=control_extension,
    )
