"""Fixtures of the speed check (frontend/e2e/speed.spec.ts). Test harness only.

    uv run python ../frontend/e2e/speed_fixtures.py         # from backend/: seed
    uv run python ../frontend/e2e/speed_fixtures.py clear   # remove them again

Seeds 20 projects ("Speed check 01" ... "Speed check 20") into the e2e tenant A, straight into
the database as the table owner: each has a baseline and two later P6 updates, cost elements
with a budget snapshot, actual cost and confirmed links (so earned value shows), incoming mail
awaiting a reply, change records, and two running clocks (one of ours, one of theirs). The rows
are the ones the backend's own speed test seeds (``tests/overview/seeding.py``). Safe to repeat:
the projects of an earlier run are removed first.
"""

import asyncio
import sys
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from app.config import get_settings  # noqa: E402
from tests.overview.seeding import seed_project  # noqa: E402

TENANT_A = uuid.UUID("11111111-1111-1111-1111-111111111111")  # ali, pat, vic (keycloak realm)
PROJECTS = 20
PREFIX = "Speed check"


async def build(*, clear_only: bool = False) -> None:
    owner = create_async_engine(get_settings().database_owner_url)
    try:
        async with owner.begin() as conn:
            old = (
                (
                    await conn.execute(
                        text("select id from projects where tenant_id = :t and name like :n"),
                        {"t": TENANT_A, "n": f"{PREFIX} %"},
                    )
                )
                .scalars()
                .all()
            )
            if old:
                contracts = "select id from contracts where project_id = any(:p)"
                for table in ("clocks", "possible_events", "notice_duties", "registers"):
                    await conn.execute(
                        text(f"delete from {table} where contract_id in ({contracts})"),
                        {"p": old},
                    )
                await conn.execute(
                    text("delete from contracts where project_id = any(:p)"), {"p": old}
                )
                await conn.execute(text("delete from projects where id = any(:p)"), {"p": old})
        if clear_only:
            print(f"removed {len(old)} projects named '{PREFIX} NN' from tenant {TENANT_A}")
            return
        today = date.today()
        for n in range(1, PROJECTS + 1):
            await seed_project(owner, TENANT_A, f"{PREFIX} {n:02d}", today, code=f"SPD-{n:02d}")
        print(f"seeded {PROJECTS} projects named '{PREFIX} NN' into tenant {TENANT_A}")
    finally:
        await owner.dispose()


if __name__ == "__main__":
    asyncio.run(build(clear_only=sys.argv[1:] == ["clear"]))
