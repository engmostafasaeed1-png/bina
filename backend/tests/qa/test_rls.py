"""Database-level tenant isolation for questions, independent of the API layer."""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session


async def test_questions_force_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = 'questions'"
                )
            )
        ).one()
    assert row.relrowsecurity is True
    assert row.relforcerowsecurity is True


async def test_other_tenant_cannot_select_a_question(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> None:
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    doc_id, question_id = uuid.uuid4(), uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                "size_bytes, page_count, has_text_layer, uploaded_by) values "
                "(:id, :t, 'T', 'other', 'k', :sha, 1, 1, false, 'u')"
            ),
            {"id": doc_id, "t": tenant_a, "sha": "b" * 64},
        )
        await conn.execute(
            text(
                "insert into questions (id, tenant_id, document_id, asked_by, question, status, "
                "answer) values (:id, :t, :d, 'u', 'q', 'answered', '{}'::jsonb)"
            ),
            {"id": question_id, "t": tenant_a, "d": doc_id},
        )
    try:
        select_question = text("select id from questions where id = :id")
        async with tenant_session(tenant_a) as session:
            own = (await session.execute(select_question, {"id": question_id})).scalar_one_or_none()
        async with tenant_session(tenant_b) as session:
            other = (
                await session.execute(select_question, {"id": question_id})
            ).scalar_one_or_none()
        assert own == question_id
        assert other is None
    finally:
        async with owner_engine.begin() as conn:  # cascades to the question
            await conn.execute(text("delete from documents where id = :id"), {"id": doc_id})
