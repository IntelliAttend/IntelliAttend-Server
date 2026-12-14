"""Admin HTTP integration: auth, capability denial and cross-tenant isolation."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

import app.core.tenancy.capability_guard as capability_guard
from app.core.database import get_session
from app.core.limiter import limiter
from app.core.tenancy.capabilities import Capability
from app.models.id_card import IdCardDomain, IdCardOrder
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.router import router as id_cards_router
from app.modules.id_cards.schemas import TemplateCreate
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.router import router as rfid_router
from app.modules.rfid.schemas import PhysicalCardCreate, PolicyCreate, ReaderCreate, ZoneCreate

TENANT = "mrcet"
OTHER = "other-college"


async def _seed(db):
    template = await IdentityCardEngine.create_template(
        db, TENANT,
        TemplateCreate(code="HTTP-T", name="HTTP template", audience="professional"),
        IdCardConfig(),
    )
    order = IdCardOrder(
        institution_id=TENANT, template_id=template.id, person_id="s1",
        person_role="student", id_code="OC-HTTP", status="ISSUED", source="TEST",
    )
    db.add(order)
    await db.flush()
    card = IdCardDomain(
        institution_id=TENANT, order_id=order.id, person_id="s1",
        person_role="student", card_number="IC-HTTP", status="ACTIVE", version=1,
    )
    db.add(card)
    await db.flush()
    await RfidRegistryService.register_card(db, TENANT, PhysicalCardCreate(uid="HTTP0001"))
    assignment = await RfidRegistryService.assign(
        db, TENANT, uid="HTTP0001", person_id="s1", person_role="student", card_id=card.id
    )
    zone = await RfidAccessResolver.create_zone(
        db, TENANT, ZoneCreate(code="HTTPZ", name="HTTP Zone", zone_type="LAB")
    )
    reader = await RfidAccessResolver.create_reader(
        db, TENANT,
        ReaderCreate(device_uid="http-reader", pairing_secret="secret-123", zone_id=zone.id),
    )
    await RfidAccessResolver.create_policy(
        db, TENANT, PolicyCreate(zone_id=zone.id, allowed_roles=["student"])
    )
    await db.commit()
    return card, assignment, reader


def _build_app(db, institution_id: str | None, *, override_authorize: bool = True):
    limiter.reset()
    app = FastAPI()
    app.include_router(id_cards_router)
    app.include_router(rfid_router)
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    async def _session():
        yield db

    app.dependency_overrides[get_session] = _session

    if override_authorize:
        ctx = SimpleNamespace(
            institution_id=institution_id, role="admin", user_id="admin-1"
        )

        async def _ctx():
            return ctx

        def _walk_dependencies(dependant):
            for sub in dependant.dependencies:
                call = sub.call
                if (
                    getattr(call, "__name__", None) == "dependency"
                    and getattr(call, "__module__", "") == "app.core.authorization"
                ):
                    app.dependency_overrides[call] = _ctx
                _walk_dependencies(sub)

        def _walk_routes(routes):
            for route in routes:
                if hasattr(route, "dependant"):
                    _walk_dependencies(route.dependant)
                nested = getattr(route, "routes", None)
                if nested is None:
                    nested = getattr(getattr(route, "original_router", None), "routes", None)
                if nested:
                    _walk_routes(nested)

        _walk_routes(app.routes)
    return app


@pytest.fixture(autouse=True)
def _allow_all_capabilities(monkeypatch):
    async def _allow(ctx, capability):
        return None

    monkeypatch.setattr(capability_guard, "ensure_capability", _allow)


async def test_admin_idcard_and_rfid_endpoints_return_tenant_data(card_db):
    card, assignment, reader = await _seed(card_db)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(card_db, TENANT)), base_url="http://test"
    ) as client:
        templates = await client.get("/api/v1/id-cards/templates")
        cards = await client.get("/api/v1/id-cards/cards")
        physical = await client.get("/api/v1/rfid/cards")
        assignments = await client.get("/api/v1/rfid/assignments")
        readers = await client.get("/api/v1/rfid/readers")
        policies = await client.get("/api/v1/rfid/policies")
        events = await client.get("/api/v1/rfid/events")

    assert templates.status_code == 200 and templates.json()
    assert cards.status_code == 200 and any(c["id"] == card.id for c in cards.json())
    assert physical.status_code == 200 and physical.json()
    assert assignments.status_code == 200 and any(a["id"] == assignment.id for a in assignments.json())
    assert readers.status_code == 200 and any(r["id"] == reader.id for r in readers.json())
    assert policies.status_code == 200 and policies.json()
    assert events.status_code == 200 and events.json()


async def test_capability_denial_blocks_idcard_read(card_db, monkeypatch):
    await _seed(card_db)

    async def _deny(ctx, capability):
        if capability == Capability.IDCARD_VIEW:
            raise HTTPException(
                status_code=403, detail={"error_code": "CAPABILITY_DENIED"}
            )

    monkeypatch.setattr(capability_guard, "ensure_capability", _deny)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(card_db, TENANT)), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/id-cards/cards")
    assert response.status_code == 403
    assert response.json()["detail"]["error_code"] == "CAPABILITY_DENIED"


async def test_cross_tenant_admin_sees_no_data_and_cannot_mutate(card_db):
    card, assignment, _reader = await _seed(card_db)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(card_db, OTHER)), base_url="http://test"
    ) as client:
        cards = await client.get("/api/v1/id-cards/cards")
        physical = await client.get("/api/v1/rfid/cards")
        detail = await client.get(f"/api/v1/id-cards/cards/{card.id}")
        release = await client.post(
            f"/api/v1/rfid/assignments/{assignment.id}/release",
            json={"reason": "Cross tenant attempt"},
        )
    assert cards.status_code == 200 and cards.json() == []
    assert physical.status_code == 200 and physical.json() == []
    assert detail.status_code == 404
    assert release.status_code == 404
    assert release.json()["detail"]["error_code"] == "ASSIGNMENT_NOT_FOUND"


async def test_admin_endpoints_require_authentication(card_db):
    """Without a user token the admin router refuses the request."""
    await _seed(card_db)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(card_db, TENANT, override_authorize=False)),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/id-cards/cards")
    assert response.status_code in (401, 403)
