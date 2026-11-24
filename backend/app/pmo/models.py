import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKeyConstraint,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base
from app.projects import models as _projects  # noqa: F401  (the tables the keys point at)

SourceKind = Literal["p6_xer", "p6_xml", "aconex", "unifier", "erp"]
FileRole = Literal["primary", "attachments"]
ImportStatus = Literal["queued", "parsing", "needs_mapping", "done", "failed"]
RUNNING: tuple[str, ...] = ("queued", "parsing")  # statuses of an import whose job has not ended


class PmoProject(Base):
    """A project's PMO settings. Tenant-scoped by row-level security (migration 0019)."""

    __tablename__ = "pmo_projects"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    currency: Mapped[str | None] = mapped_column(Text)
    own_organisation: Mapped[str | None] = mapped_column(Text)
    erp_system: Mapped[str | None] = mapped_column(Text)
    erp_project_ref: Mapped[str | None] = mapped_column(Text)
    p6_project_code: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PmoImport(Base):
    """One upload and the report of what became of it."""

    __tablename__ = "pmo_imports"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    source_kind: Mapped[SourceKind] = mapped_column(Text)
    profile_key: Mapped[str | None] = mapped_column(Text)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[ImportStatus] = mapped_column(Text, server_default=text("'queued'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mapping_proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result_ref: Mapped[uuid.UUID | None]
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PmoImportFile(Base):
    """A stored file of an import. Files of a failed import are inactive."""

    __tablename__ = "pmo_import_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    role: Mapped[FileRole] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class PmoMapping(Base):
    """The column mapping a tenant confirmed for a profile; later files with the same headers
    use it without asking. Tenant-scoped by row-level security (migration 0020)."""

    __tablename__ = "pmo_mappings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    profile_key: Mapped[str] = mapped_column(Text, primary_key=True)
    mapping: Mapped[dict[str, Any]] = mapped_column(JSONB)
    value_maps: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    confirmed_by: Mapped[str] = mapped_column(Text)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
