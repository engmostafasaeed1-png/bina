"""Contract role per project: contractor, employer (developer) or employer's agent

Revision ID: 0025
Revises: 0024

A project says which side of the contract the tenant is on. Existing projects are contractor
projects, so the column defaults to ``contractor``. The runtime role already holds update on
``projects`` (0001's default privileges), so no grant changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("contract_role", sa.Text(), nullable=False, server_default="contractor"),
    )
    op.create_check_constraint(
        "projects_contract_role_check",
        "projects",
        "contract_role in ('contractor', 'employer', 'employer_agent')",
    )


def downgrade() -> None:
    op.drop_constraint("projects_contract_role_check", "projects")
    op.drop_column("projects", "contract_role")
