"""PMO: schedule updates (P6) with their calendars, WBS, activities, relationships, assignments

Revision ID: 0021
Revises: 0020

One ``schedule_updates`` row is one P6 update of a project, keyed by its data date; the rows of
every other table hang off it. No import overwrites an update: the runtime role may insert and
select only. 0001's default privileges give ``bina_app`` every right on a new table, so this
migration revokes update and delete and then grants update of just the columns the loader fills
after the rows are in (counts, the finish date, ``path_code``, the project name) and the one
column a person changes (``is_baseline``). No delete is granted anywhere.

Dates are naive ``timestamp``: exactly what P6 wrote (project-local time), never converted.
Every child carries ``(tenant_id, update_id)`` as a composite key to its update, so a row can
never sit under an update of another tenant.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HOURS = sa.Numeric(20, 4)
TABLES = (
    "schedule_updates",
    "schedule_calendars",
    "schedule_wbs",
    "schedule_activities",
    "schedule_relationships",
    "schedule_assignments",
)


def _child(name: str, *columns: sa.schema.SchemaItem, index: tuple[str, ...]) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("update_id", sa.Uuid(), nullable=False),
        *columns,
        sa.ForeignKeyConstraint(
            ["tenant_id", "update_id"],
            ["schedule_updates.tenant_id", "schedule_updates.id"],
            name=f"{name}_tenant_update_fkey",
            ondelete="cascade",
        ),
    )
    op.create_index(f"{name}_update_idx", name, ["update_id", *index])


def upgrade() -> None:
    op.create_table(
        "schedule_updates",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("p6_project_code", sa.Text(), nullable=False),
        sa.Column("p6_project_name", sa.Text(), nullable=False),
        sa.Column("data_date", sa.DateTime(), nullable=False),
        sa.Column("finish_date", sa.DateTime(), nullable=True),
        sa.Column("finish_source", sa.Text(), nullable=True),
        sa.Column("is_baseline", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("critical_rule", sa.Text(), nullable=False),
        sa.Column("critical_float_hours", HOURS, nullable=False),
        sa.Column("activity_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("critical_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="schedule_updates_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "project_id", "data_date", name="schedule_updates_data_date_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="schedule_updates_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
            name="schedule_updates_tenant_import_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "finish_source is null or finish_source in ('p6_project','max_activity')",
            name="schedule_updates_finish_source_check",
        ),
        sa.CheckConstraint(
            "critical_rule in ('total_float','longest_path')",
            name="schedule_updates_critical_rule_check",
        ),
    )
    op.create_index(
        "schedule_updates_one_baseline_key",
        "schedule_updates",
        ["tenant_id", "project_id"],
        unique=True,
        postgresql_where=sa.text("is_baseline"),
    )

    _child(
        "schedule_calendars",
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("hours_per_day", HOURS, nullable=True),
        index=("source_id",),
    )
    _child(
        "schedule_wbs",
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("parent_source_id", sa.Text(), nullable=True),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("path_code", sa.Text(), nullable=True),
        index=("source_id",),
    )
    _child(
        "schedule_activities",
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("wbs_source_id", sa.Text(), nullable=True),
        sa.Column("calendar_source_id", sa.Text(), nullable=True),
        sa.Column("activity_type", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("total_float_hours", HOURS, nullable=True),
        sa.Column("free_float_hours", HOURS, nullable=True),
        sa.Column("is_critical", sa.Boolean(), nullable=False),
        sa.Column("driving_path", sa.Boolean(), nullable=True),
        sa.Column("original_duration_hours", HOURS, nullable=True),
        sa.Column("remaining_duration_hours", HOURS, nullable=True),
        sa.Column("percent_complete", sa.Numeric(7, 2), nullable=True),
        sa.Column("percent_type", sa.Text(), nullable=True),
        sa.Column("early_start", sa.DateTime(), nullable=True),
        sa.Column("early_finish", sa.DateTime(), nullable=True),
        sa.Column("late_start", sa.DateTime(), nullable=True),
        sa.Column("late_finish", sa.DateTime(), nullable=True),
        sa.Column("actual_start", sa.DateTime(), nullable=True),
        sa.Column("actual_finish", sa.DateTime(), nullable=True),
        sa.Column("target_start", sa.DateTime(), nullable=True),
        sa.Column("target_finish", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("update_id", "code", name="schedule_activities_update_code_key"),
        sa.UniqueConstraint(
            "update_id", "source_id", name="schedule_activities_update_source_id_key"
        ),
        sa.CheckConstraint(
            "status in ('not_started','in_progress','complete')",
            name="schedule_activities_status_check",
        ),
        sa.CheckConstraint(
            "percent_type is null or percent_type in ('duration','units','physical')",
            name="schedule_activities_percent_type_check",
        ),
        index=("early_start",),
    )
    _child(
        "schedule_relationships",
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("pred_source_id", sa.Text(), nullable=False),
        sa.Column("succ_source_id", sa.Text(), nullable=False),
        sa.Column("rel_type", sa.Text(), nullable=False),
        sa.Column("lag_hours", HOURS, nullable=False),
        sa.Column("driving", sa.Boolean(), nullable=True),
        sa.CheckConstraint(
            "rel_type in ('FS','SS','FF','SF')", name="schedule_relationships_rel_type_check"
        ),
        index=("succ_source_id",),
    )
    _child(
        "schedule_assignments",
        sa.Column("activity_source_id", sa.Text(), nullable=False),
        sa.Column("resource_code", sa.Text(), nullable=True),
        sa.Column("resource_name", sa.Text(), nullable=True),
        sa.Column("target_qty", HOURS, nullable=True),
        sa.Column("target_cost", HOURS, nullable=True),
        sa.Column("actual_cost", HOURS, nullable=True),
        sa.Column("remaining_cost", HOURS, nullable=True),
        index=("activity_source_id",),
    )

    for table in TABLES:
        enable_tenant_rls(table)
        # 0001's default privileges give bina_app every right; history is never changed.
        op.execute(f"revoke update, delete on {table} from bina_app")
    op.execute(
        "grant update (is_baseline, finish_date, finish_source, activity_count, critical_count, "
        "p6_project_name) on schedule_updates to bina_app"
    )
    op.execute("grant update (path_code) on schedule_wbs to bina_app")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
