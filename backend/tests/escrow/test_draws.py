"""Draws over HTTP on real rows: the suggested amount, freezing, uniqueness, transitions,
locking, copying and the audit trail."""

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.escrow import draws as draws_module
from app.escrow.draws import suggested_amount
from app.escrow.models import EscrowStage
from tests.escrow.helpers import (
    MANAGER,
    add_certificate,
    add_expected,
    escrow_project,
    fixed_stage,
    share_stage,
)
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

D = Decimal


def test_suggested_cumulative() -> None:
    stage = EscrowStage(release_kind="cumulative_share", release_share_pct=D("40"))
    assert suggested_amount(stage, D("12000000"), D("2500000")) == D("2300000.0000")
    assert suggested_amount(stage, D("12000000"), D("5000000")) == 0
    assert suggested_amount(stage, None, D("0")) is None


def test_suggested_fixed_ignores_collected() -> None:
    stage = EscrowStage(release_kind="fixed_amount", release_amount=D("750000"))
    assert suggested_amount(stage, None, D("0")) == D("750000")
    assert suggested_amount(stage, D("1"), D("999999")) == D("750000")


async def _create(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    stage: str,
    role: str = MANAGER,
    **body: Any,
) -> httpx.Response:
    return await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, role),
        json={"stage_id": stage, **body},
    )


async def _patch(
    client: httpx.AsyncClient, tenant: uuid.UUID, draw: str, **body: Any
) -> httpx.Response:
    return await client.patch(f"/escrow/draws/{draw}", headers=bearer(tenant, MANAGER), json=body)


async def _actions(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[str]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select action from audit_events where tenant_id = :t "
                        "and action like 'escrow.draw%' order by at, id"
                    ),
                    {"t": tenant},
                )
            )
            .scalars()
            .all()
        )


async def test_create_draw_freezes_progress_and_update(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("Foundations", "20", "40"), share_stage("Structure", "50", "60", "TWR.STR")],
        scope=["TWR.STR"],
    )
    await add_expected(client, tenant, project, "35", "TWR.STR")
    await add_expected(client, tenant, project, "22")

    first = await _create(client, tenant, project, stages[0]["id"], collected_to_date="12000000")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["status"] == "draft"
    assert D(body["suggested_amount"]) == D("4800000")
    assert D(body["requested_amount"]) == D("4800000")  # defaults to the suggestion
    assert D(body["expected_pct"]) == D("22")  # no wbs_code on the stage: the total
    assert body["schedule_update_id"] is None  # manual figures have no update
    assert "40% × SAR 12,000,000 − SAR 0 released before" in body["suggestion_explained"]["en"]
    assert "40% × 12,000,000 ر.س" in body["suggestion_explained"]["ar"]

    second = await _create(
        client,
        tenant,
        project,
        stages[1]["id"],
        collected_to_date="10000000",
        requested_amount="1000000",
    )
    assert second.status_code == 201, second.text
    assert D(second.json()["expected_pct"]) == D("35")  # the stage's own node
    assert D(second.json()["requested_amount"]) == D("1000000")  # a typed amount is kept
    assert D(second.json()["suggested_amount"]) == D("6000000")

    # later figures do not move a frozen draw
    await add_expected(client, tenant, project, "99")
    read = await client.get(f"/escrow/draws/{body['id']}", headers=bearer(tenant, "viewer"))
    assert read.status_code == 200
    assert D(read.json()["expected_pct"]) == D("22")

    listed = await client.get(f"/projects/{project}/escrow/draws", headers=bearer(tenant, "viewer"))
    assert [d["stage_id"] for d in listed.json()] == [stages[0]["id"], stages[1]["id"]]
    assert await _actions(owner_engine, tenant) == ["escrow.draw_created"] * 2


async def test_stage_without_matching_node_has_no_expected_pct(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40", "NOPE")], scope=["X"]
    )
    await add_expected(client, tenant, project, "50", "X")

    r = await _create(client, tenant, project, stages[0]["id"], requested_amount="1")

    assert r.status_code == 201, r.text
    assert r.json()["expected_pct"] is None
    assert r.json()["suggested_amount"] is None
    assert "collected" in r.json()["suggestion_explained"]["en"]


async def test_amount_needed_without_collected_or_request(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )

    r = await _create(client, tenant, project, stages[0]["id"])

    assert r.status_code == 422
    assert r.json()["code"] == "amount_needed"


async def test_fixed_stage_explained_and_defaults(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [fixed_stage("Land", "0", "750000")]
    )

    r = await _create(client, tenant, project, stages[0]["id"])

    assert r.status_code == 201, r.text
    assert D(r.json()["requested_amount"]) == D("750000")
    assert "fixed amount" in r.json()["suggestion_explained"]["en"]
    assert "SAR 750,000" in r.json()["suggestion_explained"]["en"]
    assert "ر.س" in r.json()["suggestion_explained"]["ar"]


async def test_released_before_counts_paid_and_approved(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("A", "10", "20"), share_stage("B", "20", "50"), share_stage("C", "30", "70")],
    )
    collected = {"collected_to_date": "10000000"}
    a = (await _create(client, tenant, project, stages[0]["id"], **collected)).json()
    for status in ("submitted", "approved"):
        assert (await _patch(client, tenant, a["id"], status=status)).status_code == 200
    b = (await _create(client, tenant, project, stages[1]["id"], **collected)).json()
    # A is approved for 2,000,000: B suggests 5,000,000 - 2,000,000
    assert D(b["suggested_amount"]) == D("3000000")
    for status in ("submitted", "approved"):
        assert (await _patch(client, tenant, b["id"], status=status)).status_code == 200
    paid = await _patch(client, tenant, a["id"], status="paid", amount_paid="1900000")
    assert paid.status_code == 200, paid.text
    c = (await _create(client, tenant, project, stages[2]["id"], **collected)).json()
    # A paid 1,900,000 and B approved 3,000,000 are released: 7,000,000 - 4,900,000
    assert D(c["suggested_amount"]) == D("2100000")


async def test_second_live_draw_409(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    stage = stages[0]["id"]
    assert (await _create(client, tenant, project, stage, requested_amount="1")).status_code == 201

    again = await _create(client, tenant, project, stage, requested_amount="1")

    assert again.status_code == 409, again.text
    assert again.json()["code"] == "stage_has_draw"


async def test_unique_index_race_is_409_not_500(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    stage = stages[0]["id"]
    assert (await _create(client, tenant, project, stage, requested_amount="1")).status_code == 201

    async def _no_live_draw(*args: object, **kwargs: object) -> bool:
        return False

    monkeypatch.setattr(draws_module, "has_live_draw", _no_live_draw)
    again = await _create(client, tenant, project, stage, requested_amount="1")

    assert again.status_code == 409, again.text
    assert again.json()["code"] == "stage_has_draw"


async def test_rejected_draw_then_new_draft_ok(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    stage = stages[0]["id"]
    first = (await _create(client, tenant, project, stage, requested_amount="1")).json()
    for status in ("submitted", "rejected"):
        assert (await _patch(client, tenant, first["id"], status=status)).status_code == 200

    again = await _create(client, tenant, project, stage, requested_amount="2")

    assert again.status_code == 201, again.text
    assert again.json()["status"] == "draft"


async def test_transitions(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    draw = (await _create(client, tenant, project, stages[0]["id"], requested_amount="500")).json()
    did = draw["id"]

    jump = await _patch(client, tenant, did, status="approved")
    assert jump.status_code == 409
    assert jump.json()["code"] == "bad_transition"

    sub = await _patch(client, tenant, did, status="submitted")
    assert sub.status_code == 200, sub.text
    assert sub.json()["submitted_at"] is not None
    noted = await _patch(client, tenant, did, decision_note="looks fine")
    assert noted.status_code == 200 and noted.json()["decision_note"] == "looks fine"

    approved = await _patch(client, tenant, did, status="approved")
    assert approved.status_code == 200 and approved.json()["approved_at"] is not None

    no_amount = await _patch(client, tenant, did, status="paid")
    assert no_amount.status_code == 422, no_amount.text
    assert no_amount.json()["code"] == "amount_paid_needed"

    paid = await _patch(client, tenant, did, status="paid", amount_paid="450")
    assert paid.status_code == 200, paid.text
    assert D(paid.json()["amount_paid"]) == D("450") and paid.json()["paid_at"] is not None

    back = await _patch(client, tenant, did, status="submitted")
    assert back.status_code == 409 and back.json()["code"] == "bad_transition"

    assert await _actions(owner_engine, tenant) == [
        "escrow.draw_created",
        "escrow.draw_changed",  # submitted
        "escrow.draw_changed",  # the note
        "escrow.draw_changed",  # approved
        "escrow.draw_changed",  # paid
    ]
    async with owner_engine.connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "select data from audit_events where tenant_id = :t "
                        "and action = 'escrow.draw_changed' order by at, id"
                    ),
                    {"t": tenant},
                )
            )
            .scalars()
            .all()
        )
    assert rows[0] == {
        "from": "draft",
        "to": "submitted",
        "requested_amount": "500.0000",
        "amount_paid": None,
    }
    assert rows[-1]["from"] == "approved" and rows[-1]["to"] == "paid"
    assert rows[-1]["amount_paid"] == "450.0000"


async def test_roles_and_rejection(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    stage = stages[0]["id"]
    assert (
        await _create(client, tenant, project, stage, "viewer", requested_amount="1")
    ).status_code == 403
    draw = (await _create(client, tenant, project, stage, requested_amount="1")).json()
    viewer = bearer(tenant, "viewer")
    denied = await client.patch(
        f"/escrow/draws/{draw['id']}", headers=viewer, json={"status": "submitted"}
    )
    assert denied.status_code == 403
    assert (
        await client.post(f"/escrow/draws/{draw['id']}/copy", headers=viewer)
    ).status_code == 403

    await _patch(client, tenant, draw["id"], status="submitted")
    rejected = await _patch(client, tenant, draw["id"], status="rejected", decision_note="no")
    assert rejected.status_code == 200 and rejected.json()["rejected_at"] is not None


async def test_amounts_locked_after_submit(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    cert = await add_certificate(client, tenant, project, "25")
    draw = (await _create(client, tenant, project, stages[0]["id"], requested_amount="500")).json()
    edit = await _patch(client, tenant, draw["id"], requested_amount="600", certificate_ids=[cert])
    assert edit.status_code == 200, edit.text
    assert D(edit.json()["requested_amount"]) == D("600")
    assert edit.json()["certificate_ids"] == [cert]
    await _patch(client, tenant, draw["id"], status="submitted")

    edits: list[dict[str, Any]] = [
        {"requested_amount": "700"},
        {"certificate_ids": []},
        {"evidence": []},
    ]
    for body in edits:
        r = await _patch(client, tenant, draw["id"], **body)
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "draw_locked"


async def test_unknown_references_are_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    other, other_stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    foreign_cert = await add_certificate(client, tenant, other, "25")
    stage = stages[0]["id"]
    nothing = str(uuid.uuid4())

    cases: list[tuple[dict[str, Any], str]] = [
        ({"certificate_ids": [foreign_cert]}, "unknown_certificate"),
        ({"certificate_ids": [nothing]}, "unknown_certificate"),
        ({"evidence": [{"file_id": nothing}]}, "unknown_file"),
        ({"evidence": [{"document_id": nothing}]}, "unknown_document"),
    ]
    for extra, code in cases:
        r = await _create(client, tenant, project, stage, requested_amount="1", **extra)
        assert r.status_code == 422, r.text
        assert r.json()["code"] == code
    # a stage of another project's account is unknown here
    foreign_stage = await _create(
        client, tenant, project, other_stages[0]["id"], requested_amount="1"
    )
    assert foreign_stage.status_code == 422 and foreign_stage.json()["code"] == "unknown_stage"

    both = await _create(
        client,
        tenant,
        project,
        stage,
        requested_amount="1",
        evidence=[{"file_id": nothing, "document_id": nothing}],
    )
    assert both.status_code == 422  # exactly one of file_id / document_id


async def test_document_evidence_must_belong_to_the_project(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    other, _ = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    docs = {"mine": uuid.uuid4(), "theirs": uuid.uuid4()}
    async with owner_engine.begin() as conn:
        for name, doc in docs.items():
            owner = project if name == "mine" else other
            await conn.execute(
                text(
                    "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                    "size_bytes, page_count, has_text_layer, uploaded_by) values (:d, :t, 'Spec', "
                    "'contract', 'k', :h, 1, 1, true, 'u')"
                ),
                {"d": doc, "t": tenant, "h": doc.hex + doc.hex},
            )
            contract = (
                await conn.execute(
                    text(
                        "insert into contracts (tenant_id, project_id, title, form, "
                        "governing_language, governing_law, is_main) values (:t, :p, 'C', "
                        "'fidic_1999_red', 'en', 'SA', true) returning id"
                    ),
                    {"t": tenant, "p": owner},
                )
            ).scalar_one()
            await conn.execute(
                text(
                    "insert into contract_documents (tenant_id, contract_id, document_id, role) "
                    "values (:t, :c, :d, 'general_conditions')"
                ),
                {"t": tenant, "c": contract, "d": doc},
            )

    foreign = await _create(
        client,
        tenant,
        project,
        stages[0]["id"],
        requested_amount="1",
        evidence=[{"document_id": str(docs["theirs"])}],
    )
    assert foreign.status_code == 422 and foreign.json()["code"] == "unknown_document"

    ok = await _create(
        client,
        tenant,
        project,
        stages[0]["id"],
        requested_amount="1",
        evidence=[{"document_id": str(docs["mine"])}],
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["evidence"] == [{"file_id": None, "document_id": str(docs["mine"])}]


async def test_copy_rejected_draw_to_new_draft(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    cert = await add_certificate(client, tenant, project, "25")
    draw = (
        await _create(
            client,
            tenant,
            project,
            stages[0]["id"],
            requested_amount="777",
            collected_to_date="1000",
            certificate_ids=[cert],
        )
    ).json()
    manager = bearer(tenant, MANAGER)

    early = await client.post(f"/escrow/draws/{draw['id']}/copy", headers=manager)
    assert early.status_code == 409 and early.json()["code"] == "bad_transition"

    for status in ("submitted", "rejected"):
        await _patch(client, tenant, draw["id"], status=status)
    copy = await client.post(f"/escrow/draws/{draw['id']}/copy", headers=manager)

    assert copy.status_code == 201, copy.text
    body = copy.json()
    assert body["id"] != draw["id"] and body["status"] == "draft"
    assert body["stage_id"] == stages[0]["id"]
    assert D(body["requested_amount"]) == D("777")
    assert body["certificate_ids"] == [cert]

    twice = await client.post(f"/escrow/draws/{draw['id']}/copy", headers=manager)
    assert twice.status_code == 409 and twice.json()["code"] == "stage_has_draw"
    assert "escrow.draw_copied" in await _actions(owner_engine, tenant)


async def test_missing_draw_and_non_employer_project_are_404(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    missing = await client.get(f"/escrow/draws/{uuid.uuid4()}", headers=bearer(tenant, MANAGER))
    assert missing.status_code == 404 and missing.json()["code"] == "draw_not_found"

    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    draw = (await _create(client, tenant, project, stages[0]["id"], requested_amount="1")).json()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = 'contractor' where id = :p"), {"p": project}
        )
    r = await client.get(f"/escrow/draws/{draw['id']}", headers=bearer(tenant, MANAGER))
    assert r.status_code == 404 and r.json()["code"] == "escrow_not_available"
    listed = await client.get(f"/projects/{project}/escrow/draws", headers=bearer(tenant, MANAGER))
    assert listed.status_code == 404


async def test_explanation_stays_consistent_after_later_approval(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("A", "10", "40"), share_stage("B", "20", "60")],
    )
    first = (
        await _create(client, tenant, project, stages[0]["id"], collected_to_date="12000000")
    ).json()
    second = (
        await _create(
            client,
            tenant,
            project,
            stages[1]["id"],
            collected_to_date="12000000",
            requested_amount="3000000",
        )
    ).json()
    for status in ("submitted", "approved"):
        assert (await _patch(client, tenant, second["id"], status=status)).status_code == 200

    read = await client.get(f"/escrow/draws/{first['id']}", headers=bearer(tenant, "viewer"))

    assert read.status_code == 200
    en = read.json()["suggestion_explained"]["en"]
    assert D(read.json()["suggested_amount"]) == D("4800000")
    assert en == "40% × SAR 12,000,000 − SAR 0 released before = SAR 4,800,000"
    assert en == first["suggestion_explained"]["en"]


async def test_project_delete_with_linked_draw(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    cert = await add_certificate(client, tenant, project, "25")
    up = await client.post(
        f"/projects/{project}/escrow/files",
        headers=bearer(tenant, MANAGER),
        data={"kind": "evidence"},
        files={"file": ("e.pdf", b"x", "application/pdf")},
    )
    assert up.status_code == 201, up.text
    draw = await _create(
        client,
        tenant,
        project,
        stages[0]["id"],
        requested_amount="1",
        certificate_ids=[cert],
        evidence=[{"file_id": up.json()["id"]}],
    )
    assert draw.status_code == 201, draw.text

    # a certificate a draw still uses cannot be deleted (checked at commit)
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(text("delete from escrow_certificates where id = :c"), {"c": cert})

    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from projects where id = :p"), {"p": project})
    async with owner_engine.connect() as conn:
        left = (
            await conn.execute(
                text("select count(*) from escrow_draws where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert left == 0


async def test_empty_patch_is_422_and_not_audited(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    draw = (await _create(client, tenant, project, stages[0]["id"], requested_amount="1")).json()

    r = await _patch(client, tenant, draw["id"])

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "nothing_to_change"
    assert await _actions(owner_engine, tenant) == ["escrow.draw_created"]


async def test_delete_draft_frees_the_stage(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling R23: a wrong draft is deleted (audited), not pushed through submit and reject."""
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    cert = await add_certificate(client, tenant, project, "25")
    draw = (
        await _create(
            client, tenant, project, stages[0]["id"], requested_amount="1", certificate_ids=[cert]
        )
    ).json()

    denied = await client.delete(f"/escrow/draws/{draw['id']}", headers=bearer(tenant, "viewer"))
    assert denied.status_code == 403
    r = await client.delete(f"/escrow/draws/{draw['id']}", headers=bearer(tenant, MANAGER))
    assert r.status_code == 204, r.text
    gone = await client.get(f"/escrow/draws/{draw['id']}", headers=bearer(tenant, MANAGER))
    assert gone.status_code == 404
    again = await _create(client, tenant, project, stages[0]["id"], requested_amount="2")
    assert again.status_code == 201, again.text
    assert await _actions(owner_engine, tenant) == [
        "escrow.draw_created",
        "escrow.draw_deleted",
        "escrow.draw_created",
    ]

    # only a draft can be deleted
    assert (await _patch(client, tenant, again.json()["id"], status="submitted")).status_code == 200
    r = await client.delete(f"/escrow/draws/{again.json()['id']}", headers=bearer(tenant, MANAGER))
    assert (r.status_code, r.json()["code"]) == (409, "draw_not_draft")
    missing = await client.delete(f"/escrow/draws/{uuid.uuid4()}", headers=bearer(tenant, MANAGER))
    assert missing.status_code == 404


async def test_edit_collected_on_a_draft_recomputes_the_suggestion(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("A", "10", "20"), share_stage("B", "20", "50")],
    )
    a = (
        await _create(client, tenant, project, stages[0]["id"], collected_to_date="10000000")
    ).json()
    b = (
        await _create(client, tenant, project, stages[1]["id"], collected_to_date="10000000")
    ).json()
    assert D(b["suggested_amount"]) == D("5000000")
    for status in ("submitted", "approved"):
        assert (await _patch(client, tenant, a["id"], status=status)).status_code == 200

    r = await _patch(
        client, tenant, b["id"], collected_to_date="12000000", collected_as_of="2026-06-30"
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # A is approved for 2,000,000 now: 50% x 12,000,000 - 2,000,000
    assert D(body["suggested_amount"]) == D("4000000")
    assert D(body["collected_to_date"]) == D("12000000")
    assert body["collected_as_of"] == "2026-06-30"
    assert D(body["requested_amount"]) == D("5000000")  # the request is the user's own
    assert "2,000,000 released before" in body["suggestion_explained"]["en"]

    # locked once submitted
    assert (await _patch(client, tenant, b["id"], status="submitted")).status_code == 200
    r = await _patch(client, tenant, b["id"], collected_to_date="1")
    assert (r.status_code, r.json()["code"]) == (409, "draw_locked")
