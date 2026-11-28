import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import DateTime, ForeignKeyConstraint, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base

ContractRole = Literal["contractor", "employer", "employer_agent"]


class Project(Base):
    """A construction project. Tenant-scoped by row-level security (migration 0006)."""

    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    # Which side of the contract the tenant is on for this project (migration 0025).
    contract_role: Mapped[str] = mapped_column(Text, server_default=text("'contractor'"))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Contract(Base):
    """A contract within a project; exactly one per project is the main contract."""

    __tablename__ = "contracts"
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
    title: Mapped[str] = mapped_column(Text)
    form: Mapped[str] = mapped_column(Text)
    governing_language: Mapped[str] = mapped_column(Text)
    governing_law: Mapped[str] = mapped_column(Text)
    is_main: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContractDocument(Base):
    """Links a document to a contract with the part it plays (general conditions, ...)."""

    __tablename__ = "contract_documents"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "contract_id"], ["contracts.tenant_id", "contracts.id"]),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    tenant_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(Text)


class Letter(Base):
    """A letter (a document) filed against a contract, with the state of its reading."""

    __tablename__ = "letters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        # The contract must belong to the letter's project (migration 0009).
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "contract_id"],
            ["contracts.tenant_id", "contracts.project_id", "contracts.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    reading_status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    # Where the reading came from (migration 0032), as on ``Question``.
    ai_provider: Mapped[str | None] = mapped_column(Text)
    ai_verification: Mapped[str | None] = mapped_column(Text)
    uncited_count: Mapped[int] = mapped_column(server_default=text("0"))
    invalid_count: Mapped[int] = mapped_column(server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
