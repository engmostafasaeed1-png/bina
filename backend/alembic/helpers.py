"""Helpers shared by migrations. Import in a migration with ``from helpers import ...``."""

from alembic import op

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
