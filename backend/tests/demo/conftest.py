"""Fixtures for the wipe and seed tests: the Compose S3 store (a test bucket)."""

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from botocore.exceptions import BotoCoreError

from app.documents.storage import ObjectStore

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
