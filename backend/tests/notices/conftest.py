"""Fixtures for notice register tests: real Postgres and S3, scripted fake model backend."""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date

import httpx
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.types import Citation, ExtractedRecord
from app.directory import DirectoryUser, FakeDirectory, get_directory
from app.documents.storage import ObjectStore
from app.main import create_app
from tests.documents.conftest import make_user, oidc_patched, store, tenants

__all__ = [
    "client",
    "make_user",
    "oidc_patched",
    "owners",
    "register_tenants",
    "store",
    "tenants",
]


@pytest_asyncio.fixture
async def register_tenants(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their projects (cascading to registers) and jobs go afterwards.

    Claims and clocks go first: they refuse the cascade from their contract, event and duty.
    """
    yield tenants
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from claims where tenant_id = any(:ids)"), {"ids": tenants})
        await conn.execute(text("delete from clocks where tenant_id = any(:ids)"), {"ids": tenants})
        await conn.execute(text("delete from jobs where tenant_id = any(:ids)"), {"ids": tenants})
        await conn.execute(
            text("delete from projects where tenant_id = any(:ids)"), {"ids": tenants}
        )


# Keycloak user ids the clock tests pick as owners; every test tenant's directory has them.
OWNER_IDS = ("kc-owner-1", "kc-owner-2", "kc", "kc-claims-lead")


def owners(*tenant_ids: uuid.UUID) -> FakeDirectory:
    """A directory in which each of ``tenant_ids`` has the users ``OWNER_IDS``."""
    return FakeDirectory(
        {
            tenant: [
                DirectoryUser(user_id, user_id, f"{user_id}@example.com", frozenset({"viewer"}))
                for user_id in OWNER_IDS
            ]
            for tenant in tenant_ids
        }
    )


@pytest_asyncio.fixture
async def client(register_tenants: list[uuid.UUID]) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_directory] = lambda: owners(*register_tenants)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@dataclass
class SeededContract:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    contract_id: uuid.UUID
    documents: dict[str, uuid.UUID] = field(default_factory=dict)  # role -> document id
    titles: dict[uuid.UUID, str] = field(default_factory=dict)


async def seed_contract(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    *,
    form: str = "fidic_2017_red",
    law: str = "SA",
    roles: tuple[str, ...] = ("general_conditions", "particular_conditions"),
) -> SeededContract:
    """A project with one main contract and one stored PDF per role in ``roles``."""
    seeded = SeededContract(tenant_id=tenant, project_id=uuid.uuid4(), contract_id=uuid.uuid4())
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into projects (id, tenant_id, name, code, created_by) "
                "values (:id, :t, 'Tower', 'TWR', 'u')"
            ),
            {"id": seeded.project_id, "t": tenant},
        )
        await conn.execute(
            text(
                "insert into contracts (id, tenant_id, project_id, title, form, "
                "governing_language, governing_law, is_main) "
                "values (:id, :t, :p, 'Main works', :form, 'en', :law, true)"
            ),
            {
                "id": seeded.contract_id,
                "t": tenant,
                "p": seeded.project_id,
                "form": form,
                "law": law,
            },
        )
        for role in roles:
            doc_id = uuid.uuid4()
            key = f"{tenant}/{doc_id}.pdf"
            title = {"general_conditions": "GC", "particular_conditions": "PC"}.get(role, role)
            await conn.execute(
                text(
                    "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                    "size_bytes, page_count, has_text_layer, uploaded_by) values "
                    "(:id, :t, :title, 'contract', :key, :sha, 1, 120, true, 'u')"
                ),
                {"id": doc_id, "t": tenant, "title": title, "key": key, "sha": doc_id.hex * 2},
            )
            await conn.execute(
                text(
                    "insert into contract_documents (tenant_id, contract_id, document_id, role) "
                    "values (:t, :c, :d, :role)"
                ),
                {"t": tenant, "c": seeded.contract_id, "d": doc_id, "role": role},
            )
            await store.put(key, b"%PDF-1.4 " + role.encode(), "application/pdf")
            seeded.documents[role] = doc_id
            seeded.titles[doc_id] = title
    return seeded


def record(
    seeded: SeededContract,
    *,
    role: str = "general_conditions",
    page: int = 88,
    cite: bool = True,
    **fields: str,
) -> ExtractedRecord:
    """A scripted model record for 20.2.1 cited to ``role``'s ``page``; ``fields`` override."""
    values = {
        "clause_ref": "20.2.1",
        "title": "Notice of Claim",
        "kind": "notice_to_send",
        "trigger": "The Contractor considers it is entitled to additional time or payment.",
        "period_value": "28",
        "period_unit": "calendar_days",
        "month_calendar": "",
        "awareness_rule": "became aware or should have become aware",
        "from_party": "Contractor",
        "to_party": "Engineer",
        "owing_party": "contractor",
        "consequence": "Time bar: no extension and no additional payment.",
        "source_role": role,
        "follow_on": "20.2.4",
        "checklist_key": "f17_claim_notice",
        "standard_only": "no",
    }
    values.update(fields)
    citations = []
    if cite:
        doc = seeded.documents[role]
        citations.append(
            Citation(
                document_id=doc,
                document_title=seeded.titles[doc],
                start_page=page,
                end_page=page,
                cited_text="Synthetic clause wording.",
            )
        )
    return ExtractedRecord(fields=values, citations=citations)


async def job_for(owner_engine: AsyncEngine, register_id: uuid.UUID) -> uuid.UUID:
    async with owner_engine.connect() as conn:
        job_id: uuid.UUID = (
            await conn.execute(
                text("select id from jobs where kind = 'extract_register' and ref_id = :r"),
                {"r": register_id},
            )
        ).scalar_one()
    return job_id


async def add_register(
    owner_engine: AsyncEngine,
    seeded: SeededContract,
    duties: list[tuple[str, str, str]],
    *,
    version: int = 1,
) -> list[uuid.UUID]:
    """A ready register ``version`` with (clause_ref, kind, status) duties; returns duty ids."""
    register_id = uuid.uuid4()
    gc = seeded.documents.get("general_conditions") or next(iter(seeded.documents.values()))
    ids: list[uuid.UUID] = []
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into registers (id, tenant_id, contract_id, version, status) "
                "values (:id, :t, :c, :v, 'ready')"
            ),
            {"id": register_id, "t": seeded.tenant_id, "c": seeded.contract_id, "v": version},
        )
        for clause_ref, kind, status in duties:
            duty_id = uuid.uuid4()
            decided = status != "proposed"
            await conn.execute(
                text(
                    "insert into notice_duties (id, tenant_id, register_id, contract_id, "
                    "clause_ref, title, kind, trigger_text, period_value, period_unit, "
                    "source_role, citations, status, decided_by, decided_at, reject_reason) "
                    "values (:id, :t, :r, :c, :ref, :title, :kind, 'An event happens.', 28, "
                    "'calendar_days', 'general_conditions', cast(:cit as jsonb), :status, "
                    ":by, case when :decided then now() end, :reason)"
                ),
                {
                    "id": duty_id,
                    "t": seeded.tenant_id,
                    "r": register_id,
                    "c": seeded.contract_id,
                    "ref": clause_ref,
                    "title": f"Duty {clause_ref}",
                    "kind": kind,
                    "cit": json.dumps(
                        [
                            {
                                "document_id": str(gc),
                                "document_title": "GC",
                                "start_page": 1,
                                "end_page": 1,
                                "cited_text": "Synthetic.",
                            }
                        ]
                    ),
                    "status": status,
                    "by": "cm-1" if decided else None,
                    "decided": decided,
                    "reason": "Not a duty." if status == "rejected" else None,
                },
            )
            ids.append(duty_id)
    return ids


async def add_contract(
    owner_engine: AsyncEngine, seeded: SeededContract, *, project_id: uuid.UUID | None = None
) -> SeededContract:
    """A second (not main) contract in ``seeded``'s project, or in a new project."""
    other = SeededContract(
        tenant_id=seeded.tenant_id,
        project_id=project_id or seeded.project_id,
        contract_id=uuid.uuid4(),
        documents=dict(seeded.documents),
        titles=dict(seeded.titles),
    )
    async with owner_engine.begin() as conn:
        if project_id is not None:
            await conn.execute(
                text(
                    "insert into projects (id, tenant_id, name, code, created_by) "
                    "values (:id, :t, 'Mall', 'MLL', 'u') on conflict do nothing"
                ),
                {"id": project_id, "t": seeded.tenant_id},
            )
        await conn.execute(
            text(
                "insert into contracts (id, tenant_id, project_id, title, form, "
                "governing_language, governing_law, is_main) "
                "values (:id, :t, :p, 'Subcontract', 'fidic_2017_red', 'en', 'SA', :main)"
            ),
            {
                "id": other.contract_id,
                "t": seeded.tenant_id,
                "p": other.project_id,
                "main": project_id is not None,
            },
        )
    return other


async def seed_letter(
    owner_engine: AsyncEngine, store: ObjectStore, seeded: SeededContract
) -> tuple[uuid.UUID, uuid.UUID]:
    """A stored letter PDF filed against ``seeded``'s contract; returns (letter id, doc id)."""
    letter_id, doc_id = uuid.uuid4(), uuid.uuid4()
    key = f"{seeded.tenant_id}/{doc_id}.pdf"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                "size_bytes, page_count, has_text_layer, uploaded_by) values "
                "(:id, :t, 'Letter 7', 'correspondence', :key, :sha, 1, 2, true, 'u')"
            ),
            {"id": doc_id, "t": seeded.tenant_id, "key": key, "sha": doc_id.hex * 2},
        )
        await conn.execute(
            text(
                "insert into letters (id, tenant_id, project_id, contract_id, document_id) "
                "values (:id, :t, :p, :c, :d)"
            ),
            {
                "id": letter_id,
                "t": seeded.tenant_id,
                "p": seeded.project_id,
                "c": seeded.contract_id,
                "d": doc_id,
            },
        )
    await store.put(key, b"%PDF-1.4 letter", "application/pdf")
    return letter_id, doc_id


def letter_record(
    doc_id: uuid.UUID,
    *,
    cite: bool = True,
    cited_text: str = "We instruct you to stop work.",
    **fields: str,
) -> ExtractedRecord:
    """A scripted letter_events record cited to page 1 of the letter; ``fields`` override."""
    values = {
        "kind": "trigger",
        "duty_clause_ref": "20.2.1",
        "what": "The Engineer instructed the Contractor to suspend work on Level 3.",
        "event_date": "2026-11-02",
        "event_date_text": "2 November 2026",
        "confidence": "high",
    }
    values.update(fields)
    citations = (
        [
            Citation(
                document_id=doc_id,
                document_title="Letter 7",
                start_page=1,
                end_page=1,
                cited_text=cited_text,
            )
        ]
        if cite
        else []
    )
    return ExtractedRecord(fields=values, citations=citations)


async def add_event(
    owner_engine: AsyncEngine,
    seeded: SeededContract,
    duty_id: uuid.UUID | None,
    event_date: date | None,
    *,
    letter_id: uuid.UUID | None = None,
    letter_doc: uuid.UUID | None = None,
) -> uuid.UUID:
    """A proposed event: manual, or AI-read from ``letter_id`` (cited to ``letter_doc``)."""
    event_id = uuid.uuid4()
    ai = letter_id is not None
    citations = (
        [
            {
                "document_id": str(letter_doc),
                "document_title": "Letter 7",
                "start_page": 1,
                "end_page": 1,
                "cited_text": "Synthetic.",
            }
        ]
        if ai
        else []
    )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into possible_events (id, tenant_id, letter_id, contract_id, duty_id, "
                "kind, what, event_date, confidence, citations, source) values (:id, :t, :l, "
                ":c, :d, 'trigger', 'Access to Level 3 was refused.', :ed, :conf, "
                "cast(:cit as jsonb), :src)"
            ),
            {
                "id": event_id,
                "t": seeded.tenant_id,
                "l": letter_id,
                "c": seeded.contract_id,
                "d": duty_id,
                "ed": event_date,
                "conf": "high" if ai else None,
                "cit": json.dumps(citations),
                "src": "ai" if ai else "manual",
            },
        )
    return event_id


async def chain_duties(
    owner_engine: AsyncEngine, notice_id: uuid.UUID, claim_id: uuid.UUID
) -> None:
    """Make ``notice_id`` name ``claim_id``'s clause as its follow-on, the claim 84 days."""
    async with owner_engine.begin() as conn:
        ref = (
            await conn.execute(
                text("select clause_ref from notice_duties where id = :id"), {"id": claim_id}
            )
        ).scalar_one()
        await conn.execute(
            text("update notice_duties set follow_on_refs = array[:ref] where id = :id"),
            {"ref": ref, "id": notice_id},
        )
        await conn.execute(
            text("update notice_duties set period_value = 84 where id = :id"), {"id": claim_id}
        )
