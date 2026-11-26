"""pmo_links: a person can link a rejected pair again

Revision ID: 0028
Revises: 0027

A rejected or unlinked pair can be linked again (ruling FW-R2): a manual link of the pair makes
the rejected link ``confirmed`` with ``basis = 'manual'`` and ``confidence = 'high'``, as a new
manual link would be. So ``bina_app`` may also update those two columns; the ends and the kind of
a link still never change, and nothing is deleted.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("grant update (basis, confidence) on pmo_links to bina_app")


def downgrade() -> None:
    op.execute("revoke update (basis, confidence) on pmo_links from bina_app")
