"""Device-only RFID auth: reader credentials, no user token, reader tenant."""

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core.database import get_session
from app.core.limiter import limiter
from app.core.tenancy.manifest import RouteClass, classify
from app.models.institution_module import InstitutionModule
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.router import device_router
from app.modules.rfid.schemas import (
    PhysicalCardCreate,
    PolicyCreate,
    ReaderCreate,
    ZoneCreate,
)

TENANT = "mrcet"
HEADERS = {"X-Reader-Device-Uid": "dev-reader-01", "X-Reader-Secret": "device-secret-1"}


async def _seed_reader_and_card(db):
    db.add_all(
        [
            InstitutionModule(
                institution_id=TENANT, module_code="attendance_core", enabled=True, config={}
            ),
            InstitutionModule(
                institution_id=TENANT, module_code="rfid_access", enabled=True, config={}
            ),
        ]
    )
    await db.flush()
    zone = await RfidAccessResolver.create_zone(
        db, TENANT, ZoneCreate(code="DEVICE-LAB", name="Device Lab", zone_type="LAB")
    )
    reader = await RfidAccessResolver.create_reader(
        db, TENANT, ReaderCreate(
            device_uid=HEADERS["X-Reader-Device-Uid"],
            pairing_secret=HEADERS["X-Reader-Secret"],
            zone_id=zone.id,
        )
    )
    await RfidAccessResolver.create_policy(
        db,
        TENANT,
        PolicyCreate(zone_id=zone.id, allowed_roles=["student"], require_active_card=False),
    )
    await RfidRegistryService.register_card(db, TENANT, PhysicalCardCreate(uid="DEV00001"))
    await RfidRegistryService.assign(
        db, TENANT, uid="DEV00001", person_id="s1", person_role="student"
    )
    await db.commit()
    return reader


def _client(db):
    limiter.reset()  # each test gets a clean in-memory rate-limit bucket
    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(device_router)

    async def _override():
        yield db

    app.dependency_overrides[get_session] = _override
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_resolve_works_with_reader_credentials_only(card_db):
    """No Authorization header: the reader is the only identity."""
    await _seed_reader_and_card(card_db)
    body = {
        "reader_device_uid": HEADERS["X-Reader-Device-Uid"],
        "uid": "DEV00001",
    }
    async with _client(card_db) as client:
        response = await client.post("/api/v1/rfid/resolve", json=body, headers=HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["decision"] == "ALLOW"
    assert response.json()["person_id"] == "s1"


async def test_resolve_rejects_wrong_reader_secret(card_db):
    await _seed_reader_and_card(card_db)
    bad = dict(HEADERS, **{"X-Reader-Secret": "wrong-secret"})
    async with _client(card_db) as client:
        response = await client.post(
            "/api/v1/rfid/resolve",
            json={"reader_device_uid": HEADERS["X-Reader-Device-Uid"], "uid": "DEV00001"},
            headers=bad,
        )
    assert response.status_code == 401
    assert response.json()["detail"]["error_code"] == "READER_AUTH_FAILED"


async def test_resolve_rejects_payload_reader_mismatch(card_db):
    await _seed_reader_and_card(card_db)
    async with _client(card_db) as client:
        response = await client.post(
            "/api/v1/rfid/resolve",
            json={"reader_device_uid": "another-reader", "uid": "DEV00001"},
            headers=HEADERS,
        )
    assert response.status_code == 401
    assert response.json()["detail"]["error_code"] == "READER_DEVICE_MISMATCH"


async def test_reader_event_ingest_uses_device_credentials_only(card_db):
    await _seed_reader_and_card(card_db)
    async with _client(card_db) as client:
        response = await client.post(
            "/api/v1/rfid/reader-events", json={"uid": "DEV00001"}, headers=HEADERS
        )
    assert response.status_code == 200, response.text


async def test_resolve_denied_when_rfid_module_disabled(card_db):
    await _seed_reader_and_card(card_db)
    # The schema keeps `enabled = (access_mode = 'active')` in sync, so a
    # raw `enabled = False` write violates the constraint; write both.
    module = await card_db.get(InstitutionModule, (TENANT, "rfid_access"))
    module.enabled = False
    module.access_mode = "disabled"
    await card_db.commit()
    async with _client(card_db) as client:
        response = await client.post(
            "/api/v1/rfid/resolve",
            json={"reader_device_uid": HEADERS["X-Reader-Device-Uid"], "uid": "DEV00001"},
            headers=HEADERS,
        )
    assert response.status_code == 403
    assert response.json()["detail"]["error_code"] == "MODULE_NOT_ENABLED"


async def test_device_endpoints_are_rate_limited_per_reader(card_db):
    await _seed_reader_and_card(card_db)
    body = {"reader_device_uid": HEADERS["X-Reader-Device-Uid"], "uid": "DEV00001"}
    async with _client(card_db) as client:
        statuses = []
        for _ in range(61):
            response = await client.post("/api/v1/rfid/resolve", json=body, headers=HEADERS)
            statuses.append(response.status_code)
    assert statuses[:60] == [200] * 60
    assert statuses[60] == 429


def test_manifest_classifies_device_routes():
    assert classify("/api/v1/rfid/resolve") == RouteClass.DEVICE
    assert classify("/api/v1/rfid/reader-events") == RouteClass.DEVICE
    # The admin poll endpoint must stay user/tenant gated.
    assert classify("/api/v1/rfid/reader-events/latest") == RouteClass.TENANT
