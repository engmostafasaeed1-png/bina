"""Fixtures for document tests: real Postgres (migrated to head) and the Compose S3 store.

Like the DB fixtures, the store skips the test when unreachable and fails under
BINA_REQUIRE_DB=1.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
import pytest_asyncio
from botocore.exceptions import BotoCoreError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.auth import CurrentUser
from app.config import get_settings
from app.documents.storage import ObjectStore
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS

TEST_BUCKET = "bina-test-documents"


@pytest_asyncio.fixture
async def store() -> AsyncIterator[ObjectStore]:
    object_store = ObjectStore.from_settings(bucket=TEST_BUCKET)
    try:
        await object_store.ensure_bucket()
    except (BotoCoreError, OSError) as exc:  # unreachable endpoint; auth errors propagate
        await object_store.aclose()
        if os.environ.get("BINA_REQUIRE_DB") == "1":
            pytest.fail(f"S3 required (BINA_REQUIRE_DB=1) but not reachable: {exc}")
        pytest.skip(f"S3 not reachable (start it with docker compose up -d s3): {exc}")
    yield object_store
    await object_store.aclose()


@pytest_asyncio.fixture
async def tenants(
    owner_engine: AsyncEngine, app_engine_reset: None, store: ObjectStore
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their rows and objects are removed afterwards."""
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    async with owner_engine.begin() as conn:  # bina_app cannot delete audit rows; the owner can
        await conn.execute(text("delete from documents where tenant_id = any(:ids)"), {"ids": ids})
        for table in ("tenant_holidays", "tenant_settings"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": ids}
            )
        await conn.execute(
            text("delete from audit_events where tenant_id = any(:ids)"), {"ids": ids}
        )
    for tenant in ids:
        for key in await store.keys(f"{tenant}/"):
            await store.delete(key)


def make_user(tenant_id: uuid.UUID, sub: str = "user-1") -> CurrentUser:
    return CurrentUser(
        user_id=sub, tenant_id=tenant_id, email="u@example.com", roles=frozenset({"admin"})
    )


@pytest.fixture
def oidc_patched(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Test issuer and JWKS for real tokens, keeping the real database settings.

    (``jwks_patched`` also swaps in a dummy database URL, which API tests here cannot use.)
    """
    monkeypatch.setenv("BINA_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("BINA_OIDC_AUDIENCE", AUDIENCE)
    get_settings.cache_clear()

    async def fake_fetch(issuer: str) -> dict[str, Any]:
        return JWKS

    monkeypatch.setattr(auth, "fetch_jwks", fake_fetch)
    auth.clear_jwks_cache()
    yield
    auth.clear_jwks_cache()
    get_settings.cache_clear()
