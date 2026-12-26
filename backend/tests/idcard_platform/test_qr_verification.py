"""Public QR verification: scannable URL, long-lived token, safe fields.

A printed card's QR must survive until the card's status/version changes, and a
phone scanning it must land on a public page that shows only the safe identity
set — never email, phone or address.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import jwt
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_session
from app.models.base import Base
from app.models.department import Department
from app.models.id_card import IdCardDomain, IdCardOrder, IdCardTemplate
from app.models.idcard_platform import IdcardQrConfiguration
from app.models.institution import Institution
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.modules.id_cards.public_router import router as public_router, short_router
from app.modules.idcard_platform import qr


@pytest_asyncio.fixture
async def verify_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", code="MRCET", slug="mrcet",
                                timezone="Asia/Kolkata"))
        session.add(IdcardQrConfiguration(
            id="qr_default_v1", config_key="DEFAULT", version=1, status="PUBLISHED",
            config={"expiry_seconds": 300, "payload_type": "SIGNED_TOKEN",
                    "exposed_fields": ["institution_name", "status"],
                    "verification_url": None},
            published_at=datetime.now(UTC), published_by="migration",
        ))
        session.add(User(id="s1@mrcet.ac.in", institution_id="mrcet",
                         email="s1@mrcet.ac.in", phone="9999999999",
                         role="student", name="Student One", auth_status="active",
                         is_active=True))
        session.add(Department(id="cse", institution_id="mrcet",
                               name="Computer Science", code="CSE"))
        session.add(StudentProfile(id=1, institution_id="mrcet", user_id="s1@mrcet.ac.in",
                                   roll_number="21CSE001", department_id="cse"))
        template = IdCardTemplate(institution_id="mrcet", code="STUDENT-T", name="Template",
                                  audience="student_hero", enabled=True, version=1)
        session.add(template)
        await session.flush()
        order = IdCardOrder(institution_id="mrcet", template_id=template.id,
                            person_id="s1@mrcet.ac.in", person_role="student",
                            id_code="OC-VERIFY", status="ISSUED", source="TEST")
        session.add(order)
        await session.flush()
        card = IdCardDomain(institution_id="mrcet", order_id=order.id,
                            person_id="s1@mrcet.ac.in", person_role="student",
                            card_number="IC-VERIFY", status="ISSUED", version=1)
        session.add(card)
        await session.commit()
        yield factory, card.id
    await engine.dispose()


def _public_app(factory):
    app = FastAPI()
    app.include_router(public_router)
    app.include_router(short_router)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _session
    return app


async def _client(factory):
    app = _public_app(factory)
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://testserver")


@pytest.mark.asyncio
async def test_persistent_token_has_no_expiry(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_token(session, card, persistent=True)
    payload = jwt.decode(token, settings.QR_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    assert "exp" not in payload
    assert payload["fingerprint"] == qr.status_fingerprint(card)


@pytest.mark.asyncio
async def test_short_lived_token_still_expires(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_token(session, card)
    payload = jwt.decode(token, settings.QR_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    assert "exp" in payload


@pytest.mark.asyncio
async def test_verification_url_is_scannable(verify_db, monkeypatch):
    factory, card_id = verify_db
    monkeypatch.setattr(settings, "ID_CARD_VERIFY_URL", "https://panel.example.com/verify")
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_token(session, card, persistent=True)
        url = await qr.verification_url(session, token)
    assert url.startswith("https://panel.example.com/verify?t=")
    assert token in url


@pytest.mark.asyncio
async def test_public_resolution_returns_only_safe_fields(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_token(session, card, persistent=True)
        url = await qr.verification_url(session, token)
        result = await qr.resolve_public(session, url)
        # A raw token is accepted too (older printed cards).
        assert (await qr.resolve_public(session, token))["valid"] is True

    assert result["valid"] is True
    assert result["name"] == "Student One"
    assert result["roll_number"] == "21CSE001"
    assert result["department"] == "Computer Science"
    assert result["institution_name"] == "MRCET"
    assert result["status"] == "ISSUED"
    assert "email" not in result and "phone" not in result and "address" not in result


@pytest.mark.asyncio
async def test_blocking_a_card_invalidates_its_qr(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_token(session, card, persistent=True)
        card.status = "BLOCKED"
        await session.commit()
        with pytest.raises(HTTPException) as exc:
            await qr.resolve_public(session, token)
    assert exc.value.detail["error_code"] == "QR_REVOKED"


@pytest.mark.asyncio
async def test_public_http_endpoint(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_token(session, card, persistent=True)
        url = await qr.verification_url(session, token)

    async with await _client(factory) as client:
        ok = await client.get("/api/v1/id-cards/public/verify", params={"t": url})
        assert ok.status_code == 200
        body = ok.json()
        assert body["valid"] is True
        assert body["roll_number"] == "21CSE001"
        assert "email" not in body

        bad = await client.get("/api/v1/id-cards/public/verify", params={"t": "not-a-token"})
        assert bad.status_code == 200
        assert bad.json()["valid"] is False
        assert bad.json()["reason"] == "QR_INVALID"

        missing = await client.get("/api/v1/id-cards/public/verify")
        assert missing.status_code == 200
        assert missing.json()["reason"] == "MISSING_TOKEN"


@pytest.mark.asyncio
async def test_short_token_is_stable_short_and_scannable(verify_db, monkeypatch):
    factory, card_id = verify_db
    monkeypatch.setattr(settings, "ID_CARD_VERIFY_URL", "https://panel.example.com/verify")
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_short_token(session, card)
        assert len(token) <= 12
        again = await qr.issue_short_token(session, card)
        assert again == token
        assert await qr.verification_short_url(session, token) == (
            f"https://panel.example.com/v/{token}"
        )
        await session.commit()


@pytest.mark.asyncio
async def test_short_token_resolves_with_the_same_safe_fields(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_short_token(session, card)
        await session.commit()
        result = await qr.resolve_short_token(session, token)

    assert result["valid"] is True
    assert result["name"] == "Student One"
    assert result["roll_number"] == "21CSE001"
    assert "email" not in result and "phone" not in result


@pytest.mark.asyncio
async def test_blocking_a_card_invalidates_its_short_token(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_short_token(session, card)
        await session.commit()
        card.status = "BLOCKED"
        await session.commit()
        with pytest.raises(HTTPException) as exc:
            await qr.resolve_short_token(session, token)
    assert exc.value.detail["error_code"] == "QR_REVOKED"


@pytest.mark.asyncio
async def test_short_http_endpoint(verify_db):
    factory, card_id = verify_db
    async with factory() as session:
        card = await session.get(IdCardDomain, card_id)
        token = await qr.issue_short_token(session, card)
        await session.commit()

    async with await _client(factory) as client:
        ok = await client.get(f"/v/{token}")
        assert ok.status_code == 200
        body = ok.json()
        assert body["valid"] is True
        assert body["roll_number"] == "21CSE001"
        assert "email" not in body

        bad = await client.get("/v/unknown-token")
        assert bad.status_code == 200
        assert bad.json()["valid"] is False
        assert bad.json()["reason"] == "QR_INVALID"
