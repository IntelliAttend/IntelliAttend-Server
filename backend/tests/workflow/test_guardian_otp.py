"""Guardian phone OTP: WhatsApp send/verify/consume lifecycle."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from tests.workflow.test_admission_spine import TENANT_ID, _seed_flow


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


@pytest.fixture
def fake_whatsapp(monkeypatch):
    import app.services.guardian_otp as otp_module

    sent: list[tuple[str, str]] = []

    async def _fake_send(jid: str, text: str):
        sent.append((jid, text))
        return {"ok": True}

    monkeypatch.setattr(otp_module, "send_text", _fake_send)
    monkeypatch.setattr(otp_module.settings, "OPENWA_ENABLED", True)
    monkeypatch.setattr(otp_module.settings, "GUARDIAN_OTP_WHATSAPP_ENABLED", True)
    monkeypatch.setattr(otp_module.settings, "OTP_DEV_ECHO", False)
    return sent


def _code_from(sent: list[tuple[str, str]]) -> str:
    match = re.search(r"\b(\d{6})\b", sent[-1][1])
    assert match is not None
    return match.group(1)


@pytest.mark.asyncio
async def test_send_verify_then_consumed_on_create(session, fake_whatsapp):
    from app.services.guardian_otp import GuardianOtpService, OtpError

    await _seed_flow(session)
    result = await GuardianOtpService.send_guardian_otp(session, phone="9000000099")
    await session.commit()
    assert result["sent"] is True
    assert result["dev_code"] is None
    assert fake_whatsapp[0][0] == "919000000099@c.us"
    code = _code_from(fake_whatsapp)

    # Resend inside the cooldown is refused.
    with pytest.raises(OtpError, match="wait"):
        await GuardianOtpService.send_guardian_otp(session, phone="9000000099")

    wrong = "000000" if code != "000000" else "111111"
    with pytest.raises(OtpError, match="Incorrect code"):
        await GuardianOtpService.verify_guardian_otp(session, phone="9000000099", code=wrong)

    verified = await GuardianOtpService.verify_guardian_otp(
        session, phone="+91 9000000099", code=code
    )
    assert verified["verified"] is True

    from app.modules.admissions.service import AdmissionService

    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Otp Student", "guardian_phone": "+91 9000000099"},
        created_by="u-1", session=session,
    )
    detail = await AdmissionService.get(session, enquiry["id"])
    assert detail["guardian_phone_verified_at"] is not None

    # Single-use: a second admission with the same phone is not stamped.
    second = await AdmissionService.create_enquiry(
        {"student_name": "Otp Student Two", "guardian_phone": "9000000099"},
        created_by="u-1", session=session,
    )
    detail2 = await AdmissionService.get(session, second["id"])
    assert detail2["guardian_phone_verified_at"] is None


@pytest.mark.asyncio
async def test_expired_code_rejected(session, fake_whatsapp):
    from app.models.phone_otp import PhoneOtpChallenge
    from app.services.guardian_otp import GuardianOtpService, OtpError

    await GuardianOtpService.send_guardian_otp(session, phone="9000000099")
    await session.commit()
    code = _code_from(fake_whatsapp)

    row = (await session.execute(select(PhoneOtpChallenge))).scalar_one()
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await session.flush()

    with pytest.raises(OtpError, match="expired"):
        await GuardianOtpService.verify_guardian_otp(session, phone="9000000099", code=code)


@pytest.mark.asyncio
async def test_delivery_unconfigured_is_honest_and_dev_echo_works(session, monkeypatch):
    import app.services.guardian_otp as otp_module
    from app.services.guardian_otp import GuardianOtpService, OtpDeliveryError

    monkeypatch.setattr(otp_module.settings, "OPENWA_ENABLED", False)
    monkeypatch.setattr(otp_module.settings, "OTP_DEV_ECHO", False)
    with pytest.raises(OtpDeliveryError, match="not configured"):
        await GuardianOtpService.send_guardian_otp(session, phone="9000000099")

    monkeypatch.setattr(otp_module.settings, "OTP_DEV_ECHO", True)
    result = await GuardianOtpService.send_guardian_otp(session, phone="9000000099")
    assert result["sent"] is True
    assert result["dev_code"] is not None and len(result["dev_code"]) == 6


@pytest.mark.asyncio
async def test_verified_identity_lock_and_phone_reverify(session, fake_whatsapp):
    """Once verified, student/guardian identity is locked in the admission:
    edits refuse, phone changes require re-verification of the new number,
    and a verified new number restamps the lock."""
    from app.modules.admissions.service import AdmissionService, AdmissionStateError
    from app.services.guardian_otp import GuardianOtpService

    await _seed_flow(session)
    await GuardianOtpService.send_guardian_otp(session, phone="9000000099")
    await session.commit()
    code = _code_from(fake_whatsapp)
    await GuardianOtpService.verify_guardian_otp(session, phone="9000000099", code=code)

    enquiry = await AdmissionService.create_enquiry(
        {
            "student_name": "Lock Test",
            "guardian_name": "Lock Parent",
            "guardian_relation": "Father",
            "guardian_occupation": "Teacher",
            "guardian_phone": "9000000099",
        },
        created_by="u-1", session=session,
    )
    detail = await AdmissionService.get(session, enquiry["id"])
    assert detail["guardian_phone_verified_at"] is not None

    base = {
        "student_name": "Lock Test",
        "guardian_name": "Lock Parent",
        "guardian_relation": "Father",
        "guardian_occupation": "Teacher",
        "guardian_phone": "9000000099",
    }

    # Identity change on a verified admission is refused.
    with pytest.raises(AdmissionStateError, match="locked"):
        await AdmissionService.update_enquiry(
            enquiry["id"], {**base, "student_name": "Changed Name"},
            actor_id="u-1", session=session,
        )

    # Phone change without verifying the new number is refused.
    with pytest.raises(AdmissionStateError, match="Verify the new guardian phone"):
        await AdmissionService.update_enquiry(
            enquiry["id"], {**base, "guardian_phone": "9000000088"},
            actor_id="u-1", session=session,
        )

    # Verify the new number, then the change goes through and re-stamps.
    await GuardianOtpService.send_guardian_otp(session, phone="9000000088")
    await session.commit()
    code2 = _code_from(fake_whatsapp)
    await GuardianOtpService.verify_guardian_otp(session, phone="9000000088", code=code2)

    await AdmissionService.update_enquiry(
        enquiry["id"], {**base, "guardian_phone": "9000000088"},
        actor_id="u-1", session=session,
    )
    detail = await AdmissionService.get(session, enquiry["id"])
    assert detail["guardian_phone"] == "9000000088"
    assert detail["guardian_phone_verified_at"] is not None
