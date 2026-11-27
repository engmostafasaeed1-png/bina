"""Let the runtime role delete a provider's evaluation results

Revision ID: 0032
Revises: 0031

Results belong to the model they were run on. When the platform owner changes a provider's
model, the providers API deletes that provider's results, so the runtime role needs ``delete``
on ``ai_eval_results`` (0031 granted select and insert only). Nothing else changes.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNTIME_ROLE = "bina_app"


def upgrade() -> None:
    op.execute(f"grant delete on ai_eval_results to {RUNTIME_ROLE}")


def downgrade() -> None:
    op.execute(f"revoke delete on ai_eval_results from {RUNTIME_ROLE}")
