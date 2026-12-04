import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.models import Document
from app.licensing.enforce import module_guard
from app.notices.models import Claim
from app.projects.models import Contract, ContractDocument, ContractRole, Project
from app.roles import CAN_DECIDE, CAN_READ, require_roles

router = APIRouter(tags=["projects"], dependencies=[Depends(module_guard("core"))])

ContractForm = Literal[
    "fidic_1999_red",
    "fidic_1999_yellow",
    "fidic_1999_silver",
    "fidic_2017_red",
    "fidic_2017_yellow",
    "fidic_2017_silver",
    "saudi_public_works",
    "other",
]
DocumentRole = Literal["general_conditions", "particular_conditions", "appendix", "other"]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=50)
    contract_role: ContractRole = "employer"


class ContractRoleIn(BaseModel):
    contract_role: ContractRole


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    code: str
    contract_role: ContractRole
    created_at: datetime
    # True once the other side has a claim on the project; the claims stay in view after a
    # role switch away from employer (they are kept, never deleted).
    has_claims: bool = False


async def _with_claims(session: AsyncSession, projects: list[Project]) -> list[ProjectOut]:
    """The projects as ProjectOut, each with whether it has any claim (one query)."""
    ids = [p.id for p in projects]
    with_claims = (
        set(
            (
                await session.execute(
                    select(Claim.project_id).where(Claim.project_id.in_(ids)).distinct()
                )
            ).scalars()
        )
        if ids
        else set()
    )
    return [
        ProjectOut.model_validate(p).model_copy(update={"has_claims": p.id in with_claims})
        for p in projects
    ]


class ContractIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    form: ContractForm
    governing_language: Literal["ar", "en"]
    governing_law: Literal["SA", "AE", "EG", "other"]


class ContractDocumentView(BaseModel):
    document_id: uuid.UUID
    title: str
    role: DocumentRole
    page_count: int


class ContractView(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    form: ContractForm
    governing_language: Literal["ar", "en"]
    governing_law: Literal["SA", "AE", "EG", "other"]
    is_main: bool
    documents: list[ContractDocumentView]
    has_general_conditions: bool


class DocumentRoleIn(BaseModel):
    role: DocumentRole


async def contract_view(session: AsyncSession, contract: Contract) -> ContractView:
    rows = await session.execute(
        select(
            ContractDocument.document_id, Document.title, ContractDocument.role, Document.page_count
        )
        .join(
            Document,
            (Document.tenant_id == ContractDocument.tenant_id)
            & (Document.id == ContractDocument.document_id),
        )
        .where(ContractDocument.contract_id == contract.id)
        .order_by(Document.title, ContractDocument.document_id)
    )
    documents = [
        ContractDocumentView.model_validate(
            {
                "document_id": r.document_id,
                "title": r.title,
                "role": r.role,
                "page_count": r.page_count,
            }
        )
        for r in rows
    ]
    return ContractView.model_validate(
        {
            "id": contract.id,
            "project_id": contract.project_id,
            "title": contract.title,
            "form": contract.form,
            "governing_language": contract.governing_language,
            "governing_law": contract.governing_law,
            "is_main": contract.is_main,
            "documents": documents,
            "has_general_conditions": any(d.role == "general_conditions" for d in documents),
        }
    )


async def _contract_or_404(session: AsyncSession, contract_id: uuid.UUID) -> Contract:
    # Row-level security hides other tenants' rows, so they look exactly like missing ones.
    contract = (
        await session.execute(select(Contract).where(Contract.id == contract_id))
    ).scalar_one_or_none()
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found.")
    return contract


@router.post("/projects", status_code=201)
async def create_project(
    body: ProjectIn, user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]
) -> ProjectOut:
    async with tenant_session(user.tenant_id) as session:
        project = Project(
            tenant_id=user.tenant_id,
            name=body.name,
            code=body.code,
            contract_role=body.contract_role,
            created_by=user.user_id,
        )
        session.add(project)
        await session.flush()
        await record_event(
            session,
            user,
            "project.created",
            "project",
            str(project.id),
            data={"code": body.code, "contract_role": body.contract_role},
        )
        await session.refresh(project)
        return ProjectOut.model_validate(project)


@router.get("/projects")
async def list_projects(
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
) -> list[ProjectOut]:
    async with tenant_session(user.tenant_id) as session:
        rows = list(
            (await session.execute(select(Project).order_by(Project.created_at.desc()))).scalars()
        )
        return await _with_claims(session, rows)


@router.put("/projects/{project_id}/contract-role")
async def set_contract_role(
    project_id: uuid.UUID,
    body: ContractRoleIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ProjectOut:
    async with tenant_session(user.tenant_id) as session:
        project = (
            await session.execute(select(Project).where(Project.id == project_id).with_for_update())
        ).scalar_one_or_none()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        old = project.contract_role
        if old != body.contract_role:
            project.contract_role = body.contract_role
            await record_event(
                session,
                user,
                "project.contract_role_changed",
                "project",
                str(project_id),
                data={"from": old, "to": body.contract_role},
            )
            await session.flush()
        return (await _with_claims(session, [project]))[0]


@router.post("/projects/{project_id}/contracts", status_code=201)
async def create_contract(
    project_id: uuid.UUID,
    body: ContractIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ContractView:
    async with tenant_session(user.tenant_id) as session:
        # Lock the project so two first contracts cannot both claim to be the main one.
        project = (
            await session.execute(select(Project).where(Project.id == project_id).with_for_update())
        ).scalar_one_or_none()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        has_contract = (
            await session.execute(
                select(Contract.id).where(Contract.project_id == project_id).limit(1)
            )
        ).first()
        contract = Contract(
            tenant_id=user.tenant_id,
            project_id=project_id,
            title=body.title,
            form=body.form,
            governing_language=body.governing_language,
            governing_law=body.governing_law,
            is_main=has_contract is None,
        )
        session.add(contract)
        await session.flush()
        await record_event(
            session,
            user,
            "contract.created",
            "contract",
            str(contract.id),
            data={"project_id": str(project_id), "form": body.form, "is_main": contract.is_main},
        )
        return await contract_view(session, contract)


@router.get("/projects/{project_id}/contracts")
async def list_contracts(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> list[ContractView]:
    """The project's contracts, main contract first, then oldest first."""
    async with tenant_session(user.tenant_id) as session:
        # Row-level security hides other tenants' projects, so they are a plain 404 too.
        project = (
            await session.execute(select(Project.id).where(Project.id == project_id))
        ).scalar_one_or_none()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        contracts = (
            await session.execute(
                select(Contract)
                .where(Contract.project_id == project_id)
                .order_by(Contract.is_main.desc(), Contract.created_at, Contract.id)
            )
        ).scalars()
        return [await contract_view(session, c) for c in list(contracts)]


@router.get("/contracts/{contract_id}")
async def get_contract(
    contract_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> ContractView:
    async with tenant_session(user.tenant_id) as session:
        return await contract_view(session, await _contract_or_404(session, contract_id))


@router.put("/contracts/{contract_id}/documents/{document_id}")
async def attach_document(
    contract_id: uuid.UUID,
    document_id: uuid.UUID,
    body: DocumentRoleIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ContractView:
    async with tenant_session(user.tenant_id) as session:
        contract = await _contract_or_404(session, contract_id)
        document = (
            await session.execute(select(Document.id).where(Document.id == document_id))
        ).scalar_one_or_none()
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        statement = insert(ContractDocument).values(
            tenant_id=user.tenant_id,
            contract_id=contract_id,
            document_id=document_id,
            role=body.role,
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=["contract_id", "document_id"], set_={"role": body.role}
            )
        )
        await record_event(
            session,
            user,
            "contract.document_attached",
            "contract",
            str(contract_id),
            data={"document_id": str(document_id), "role": body.role},
        )
        return await contract_view(session, contract)


@router.delete("/contracts/{contract_id}/documents/{document_id}", status_code=204)
async def detach_document(
    contract_id: uuid.UUID,
    document_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> Response:
    async with tenant_session(user.tenant_id) as session:
        link = (
            await session.execute(
                select(ContractDocument).where(
                    ContractDocument.contract_id == contract_id,
                    ContractDocument.document_id == document_id,
                )
            )
        ).scalar_one_or_none()
        if link is None:
            raise HTTPException(
                status_code=404, detail="Document is not attached to this contract."
            )
        await session.delete(link)
        await record_event(
            session,
            user,
            "contract.document_detached",
            "contract",
            str(contract_id),
            data={"document_id": str(document_id)},
        )
    return Response(status_code=204)
