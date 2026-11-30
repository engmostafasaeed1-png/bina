"""Fixtures for the wipe and seed tests: the Compose S3 store (a test bucket), an empty demo
slot in ``platform_settings``, and the demo seed run with its jobs drained in-process."""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from botocore.exceptions import BotoCoreError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.gateway import SettingsBackends
from app.config import Settings, get_settings
from app.demo.seed import DemoUsers, demo_tenant_id, in_process_drain, reset, seed
from app.demo.wipe import wipe_tenant
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.worker.handlers import WorkerContext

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


KEY_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "licence-dev-keys" / "dev-private.pem"
USERS = DemoUsers(admin="demo-admin-sub", planner="demo-planner-sub", viewer="demo-viewer-sub")
TODAY = date.today()
_DEMO_COLUMNS = (
    "demo_tenant_id",
    "demo_seed_day",
    "demo_seed",
    "platform_tenant_id",
    "updated_by",
)


def demo_settings() -> Settings:
    return get_settings().model_copy(update={"dev_licence_key_file": str(KEY_FILE)})


@pytest_asyncio.fixture
async def demo_slot(owner_engine: AsyncEngine, store: ObjectStore) -> AsyncIterator[None]:
    """An empty demo slot in ``platform_settings`` for the test; afterwards the demo company the
    test made is wiped and deleted, and the row is put back as it was."""
    cols = ", ".join(_DEMO_COLUMNS)
    async with owner_engine.begin() as conn:
        before = dict(
            (await conn.execute(text(f"select {cols} from platform_settings where id = 1")))
            .mappings()
            .one()
        )
        await conn.execute(text("update platform_settings set demo_tenant_id = null where id = 1"))
    try:
        yield
    finally:
        made = await demo_tenant_id(owner_engine)
        if made is not None and made != before["demo_tenant_id"]:
            await wipe_tenant(owner_engine, store, made, force=True)
            async with owner_engine.begin() as conn:
                await conn.execute(text("delete from tenants where id = :t"), {"t": made})
        sets = ", ".join(f"{c} = :{c}" for c in before)
        async with owner_engine.begin() as conn:
            await conn.execute(text(f"update platform_settings set {sets} where id = 1"), before)


class DemoDirectory(FakeDirectory):
    """The three demo users, listed for whatever tenant the seed makes."""

    def __init__(self) -> None:
        super().__init__({})

    async def users(self, tenant_id: uuid.UUID) -> list[Any]:
        return USERS.directory_users()


async def seed_demo(owner: AsyncEngine, store: ObjectStore, *, again: bool = False) -> Any:
    """Seed the demo company (``reset`` with ``again``), its jobs drained in-process."""
    directory = DemoDirectory()
    ctx = WorkerContext(
        store=store, backends=SettingsBackends(), directory=directory, mailer=MemoryMailer()
    )
    run = reset if again else seed
    return await run(
        owner,
        store,
        directory,
        USERS,
        today=TODAY,
        drain=lambda tenant_id: in_process_drain(owner, ctx, tenant_id),
        settings=demo_settings(),
    )
