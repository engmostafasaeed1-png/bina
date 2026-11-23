"""tenants: read-only for the runtime role

Revision ID: 0005
Revises: 0004

Tenants are provisioned by operators (as the owner), never by the application. 0001 granted
bina_app full DML on tenants; take INSERT/UPDATE/DELETE back and keep SELECT.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("revoke insert, update, delete on tenants from bina_app")


def downgrade() -> None:
    op.execute("grant insert, update, delete on tenants to bina_app")
