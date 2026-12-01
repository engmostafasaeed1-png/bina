"""EXECUTE on the SECURITY DEFINER functions: bina_app only, never PUBLIC.

Migrations 0007, 0012, 0018 and 0034 revoke EXECUTE from PUBLIC and grant it to bina_app
*before* handing each function to its NOLOGIN owner. On RDS the migration role is not a
superuser and holds the owner roles without INHERIT, so the other order silently keeps PUBLIC's
EXECUTE (PostgreSQL only warns). The last test replays both orders as such a role.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

FUNCTIONS = {
    "claim_next_job(text[])": "bina_queue",
    "claim_due_reminders(integer)": "bina_queue",
    "licence_tenants()": "bina_licence_scan",
    "submission_token_lookup(bytea)": "bina_submission",
}


@pytest.mark.parametrize(("signature", "owner"), FUNCTIONS.items())
async def test_only_bina_app_may_execute(
    owner_engine: AsyncEngine, signature: str, owner: str
) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select p.prosecdef, p.proowner::regrole::text as owner, "
                    "has_function_privilege('public', p.oid, 'execute') as public_can, "
                    "has_function_privilege('bina_app', p.oid, 'execute') as app_can, "
                    "array(select (a).grantee::regrole::text from aclexplode(p.proacl) a "
                    "      where (a).grantee <> 0 and (a).privilege_type = 'EXECUTE' "
                    "      order by 1) as grantees, "
                    "exists(select from aclexplode(p.proacl) a where (a).grantee = 0) "
                    "  as public_in_acl "
                    "from pg_proc p where p.oid = cast(:sig as regprocedure)"
                ),
                {"sig": signature},
            )
        ).one()

    assert row.prosecdef is True
    assert row.owner == owner
    assert row.public_can is False
    assert row.public_in_acl is False
    assert row.app_can is True
    assert sorted(row.grantees) == sorted([owner, "bina_app"])


async def test_grant_order_works_for_a_non_superuser_migration_role(
    owner_engine: AsyncEngine,
) -> None:
    """The RDS role setup (rds-init.sql) in miniature, rolled back at the end."""
    sfx = uuid.uuid4().hex[:10]
    mig, own, app, schema = f"t_mig_{sfx}", f"t_own_{sfx}", f"t_app_{sfx}", f"t_fn_{sfx}"

    async def acl_has_public(conn: AsyncConnection, fn: str) -> bool:
        result = await conn.execute(
            text("select has_function_privilege('public', cast(:fn as regprocedure), 'execute')"),
            {"fn": f"{schema}.{fn}()"},
        )
        return bool(result.scalar_one())

    async with owner_engine.connect() as conn:
        tx = await conn.begin()
        try:
            await conn.execute(text(f"create role {mig} nologin nosuperuser createrole"))
            await conn.execute(text(f"create role {own} nologin nosuperuser"))
            await conn.execute(text(f"create role {app} nologin nosuperuser"))
            await conn.execute(text(f"grant {own} to {mig} with inherit false, set true"))
            await conn.execute(text(f"create schema {schema} authorization {mig}"))
            await conn.execute(text(f"set local role {mig}"))
            superuser = "select rolsuper from pg_roles where rolname = current_user"
            assert (await conn.execute(text(superuser))).scalar_one() is False
            await conn.execute(text(f"grant usage, create on schema {schema} to {own}"))
            for fn in ("fixed", "old_order"):
                await conn.execute(
                    text(
                        f"create function {schema}.{fn}() returns int language sql "
                        "security definer as 'select 1'"
                    )
                )

            # The migrations' order: revoke and grant first, then hand the function over.
            await conn.execute(text(f"revoke execute on function {schema}.fixed() from public"))
            await conn.execute(text(f"grant execute on function {schema}.fixed() to {app}"))
            await conn.execute(text(f"alter function {schema}.fixed() owner to {own}"))

            # The previous order: the ownership change first. Revoke and grant then only warn.
            await conn.execute(text(f"alter function {schema}.old_order() owner to {own}"))
            await conn.execute(text(f"revoke execute on function {schema}.old_order() from public"))
            await conn.execute(text(f"grant execute on function {schema}.old_order() to {app}"))

            await conn.execute(text("reset role"))
            assert await acl_has_public(conn, "fixed") is False
            fixed_app = (
                await conn.execute(
                    text(
                        "select has_function_privilege(:app, cast(:fn as regprocedure), "
                        "'execute'), (select proowner::regrole::text from pg_proc "
                        "where oid = cast(:fn as regprocedure))"
                    ),
                    {"app": app, "fn": f"{schema}.fixed()"},
                )
            ).one()
            assert fixed_app == (True, own)
            assert await acl_has_public(conn, "old_order") is True
        finally:
            await tx.rollback()
