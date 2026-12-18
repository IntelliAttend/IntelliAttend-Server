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

    async def _fake_send(jid: str, text: str, **kwargs):
        sent.append((jid, text))
        return {"ok": True, "messageId": "true_919000000099@c.us_FAKE"}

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
    assert "dev_code" not in result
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
    # OTP must never be returned in the API response (P0 security fix).
    assert "dev_code" not in result
    # But the code was issued (stored hashed) — verify via DB.
    from app.models.phone_otp import PhoneOtpChallenge
    row = (await session.execute(select(PhoneOtpChallenge).order_by(PhoneOtpChallenge.created_at.desc()))).scalar_one()
    assert row.code_hash and len(row.code_hash) == 64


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


# ── Admission-bound OTP (approval-dialog flow) ─────────────────────────


async def _seed_institution(session, name: str = "Sankalp School") -> None:
    from app.models.institution import Institution

    existing = await session.get(Institution, TENANT_ID)
    if existing is None:
        session.add(Institution(id=TENANT_ID, name=name, slug="sankalp", timezone="UTC"))
    else:
        existing.name = name
    await session.flush()


async def _admission_at_fee_selected(session, *, phone: str = "9000000099") -> str:
    from app.modules.admissions.service import AdmissionService
    from tests.workflow.test_admission_spine import CAPS

    enquiry = await AdmissionService.create_enquiry(
        {
            "student_name": "Aarav Sharma",
            "guardian_name": "Ramesh Sharma",
            "guardian_relation": "Father",
            "guardian_phone": phone,
        },
        created_by="u-1",
        session=session,
    )
    await AdmissionService.act(
        enquiry["id"], "submit", actor_id="u-1", actor_capabilities=CAPS, session=session
    )
    await AdmissionService.act(
        enquiry["id"], "agree_fee", actor_id="u-1", actor_capabilities=CAPS,
        fee_structure_id="fee_structure_1", session=session,
    )
    return enquiry["id"]


async def _require_guardian_otp(session) -> None:
    from app.core.settings import set_setting

    await set_setting(
        "guardian_phone_otp_required", True, scope_id=TENANT_ID, session=session
    )
    await session.flush()


def test_otp_message_template_personalisation():
    from app.services.guardian_otp import format_guardian_otp_message

    msg = format_guardian_otp_message(
        parent_name="Ramesh Sharma",
        institution_name="Sankalp School",
        student_name="Aarav",
        code="482910",
    )
    assert msg == (
        "Good Morning *Ramesh Sharma*,\n\n"
        "Welcome to *Sankalp School*! We are delighted to begin *Aarav’s* "
        "Admission journey via *IntelliAttend*.\n\n"
        "*Admission OTP:* *482910* (Valid for 10 mins)\n\n"
        "Please keep this code confidential. Do not share it with anyone "
        "except the authorized admission representative.\n\n"
        "Warm regards,\n"
        "*Sankalp School* | _Powered by IntelliAttend_"
    )
    # Names ending in s take only the curly apostrophe; markup is stripped.
    msg2 = format_guardian_otp_message(
        parent_name="James* Parent", institution_name="Sankalp School",
        student_name="James", code="123456",
    )
    assert "*James’*" in msg2
    assert "James* Parent" not in msg2


@pytest.mark.asyncio
async def test_admission_bound_send_template_verify_and_replay(session, fake_whatsapp):
    from app.modules.admissions.service import AdmissionService
    from app.services.guardian_otp import GuardianOtpService, OtpError

    await _seed_flow(session)
    await _seed_institution(session)
    admission_id = await _admission_at_fee_selected(session)

    result = await GuardianOtpService.send_admission_otp(
        session, admission_id=admission_id, actor_id="u-1"
    )
    await session.commit()
    assert result["admission_id"] == admission_id
    assert result["delivery_status"] == "accepted"  # accepted != delivered
    assert result["provider_message_id"] == "true_919000000099@c.us_FAKE"
    assert "dev_code" not in result
    assert result["masked_phone"] == "***099"
    assert fake_whatsapp[0][0] == "919000000099@c.us"
    code = _code_from(fake_whatsapp)
    sent_text = fake_whatsapp[0][1]
    assert sent_text.startswith("Good Morning *Ramesh Sharma*,")
    assert "Welcome to *Sankalp School*!" in sent_text
    assert "begin *Aarav Sharma’s* Admission journey via *IntelliAttend*" in sent_text
    assert f"*Admission OTP:* *{code}* (Valid for 10 mins)" in sent_text

    wrong = "000000" if code != "000000" else "111111"
    with pytest.raises(OtpError, match="Incorrect code"):
        await GuardianOtpService.verify_admission_otp(
            session, admission_id=admission_id, code=wrong, actor_id="u-1"
        )

    verified = await GuardianOtpService.verify_admission_otp(
        session, admission_id=admission_id, code=code, actor_id="u-1"
    )
    assert verified["verified"] is True
    detail = await AdmissionService.get(session, admission_id)
    assert detail["guardian_phone_verified_at"] is not None
    assert detail["guardian_phone_verified_by"] == "u-1"

    # Single-use: replaying the same code is refused.
    with pytest.raises(OtpError, match="already verified"):
        await GuardianOtpService.verify_admission_otp(
            session, admission_id=admission_id, code=code, actor_id="u-1"
        )

    # Audit trail carries masked phone only, never the code.
    from sqlalchemy import select as _select

    from app.models.tenant_audit import TenantAuditEvent

    rows = (
        await session.execute(
            _select(TenantAuditEvent).where(
                TenantAuditEvent.action == "guardian_otp.verified"
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert code not in str(rows[0].detail)


@pytest.mark.asyncio
async def test_admission_bound_code_cannot_verify_another_admission(session, fake_whatsapp):
    from app.modules.admissions.service import AdmissionService
    from app.services.guardian_otp import GuardianOtpService, OtpError

    await _seed_flow(session)
    await _seed_institution(session)
    first = await _admission_at_fee_selected(session, phone="9000000099")
    second = await _admission_at_fee_selected(session, phone="9000000088")

    await GuardianOtpService.send_admission_otp(
        session, admission_id=first, actor_id="u-1"
    )
    await session.commit()
    code = _code_from(fake_whatsapp)

    with pytest.raises(OtpError, match="No verification code"):
        await GuardianOtpService.verify_admission_otp(
            session, admission_id=second, code=code, actor_id="u-1"
        )
    # The legacy phone-only verify must not accept an admission-bound code.
    with pytest.raises(OtpError, match="No verification code"):
        await GuardianOtpService.verify_guardian_otp(
            session, phone="9000000099", code=code
        )
    detail = await AdmissionService.get(session, second)
    assert detail["guardian_phone_verified_at"] is None


@pytest.mark.asyncio
async def test_approve_blocked_until_otp_verified_when_required(session, fake_whatsapp):
    from app.modules.admissions.service import AdmissionService, AdmissionStateError
    from app.services.guardian_otp import GuardianOtpService
    from tests.workflow.test_admission_spine import CAPS, _seed_verified_documents

    await _seed_flow(session)
    await _seed_institution(session)
    await _require_guardian_otp(session)
    admission_id = await _admission_at_fee_selected(session)
    await _seed_verified_documents(session, admission_id)
    await session.commit()

    # Direct API approval attempt without verification is refused server-side.
    with pytest.raises(AdmissionStateError, match="WhatsApp OTP"):
        await AdmissionService.act(
            admission_id, "approve", actor_id="u-1",
            actor_capabilities=CAPS, session=session,
        )

    readiness = await AdmissionService.enrolment_readiness(session, admission_id)
    phone_check = next(c for c in readiness["checks"] if c["key"] == "phone_verified")
    assert phone_check["required"] is True and phone_check["ok"] is False

    await GuardianOtpService.send_admission_otp(
        session, admission_id=admission_id, actor_id="u-1"
    )
    await session.commit()
    code = _code_from(fake_whatsapp)
    await GuardianOtpService.verify_admission_otp(
        session, admission_id=admission_id, code=code, actor_id="u-1"
    )

    approved = await AdmissionService.act(
        admission_id, "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    assert approved["state"] == "approved"
    # Post-approval WhatsApp welcome: sent once to the verified guardian,
    # personalised, and carrying no OTP-sized code.
    assert approved["guardian_welcome_whatsapp_sent"] is True
    welcome = fake_whatsapp[-1][1]
    assert "Admission Approved" in welcome
    assert "Sankalp School" in welcome and "Aarav Sharma" in welcome
    assert not re.search(r"\b\d{6}\b", welcome)


@pytest.mark.asyncio
async def test_generic_workflow_approve_cannot_bypass_otp_gate(session, fake_whatsapp):
    from sqlalchemy import select

    from app.core.workflow import IllegalTransitionError, WorkflowEngine
    from app.models.admission import Admission
    from app.services.guardian_otp import GuardianOtpService
    from tests.workflow.test_admission_spine import CAPS

    await _seed_flow(session)
    await _seed_institution(session)
    await _require_guardian_otp(session)
    admission_id = await _admission_at_fee_selected(session)
    admission = (
        await session.execute(select(Admission).where(Admission.id == admission_id))
    ).scalar_one()
    instance_id = admission.workflow_instance_id
    await session.commit()

    with pytest.raises(IllegalTransitionError, match="WhatsApp OTP"):
        await WorkflowEngine.act(
            instance_id=instance_id, action="approve", actor_id="u-1",
            actor_capabilities=CAPS, session=session,
        )
    await session.rollback()

    await GuardianOtpService.send_admission_otp(
        session, admission_id=admission_id, actor_id="u-1"
    )
    await session.commit()
    code = _code_from(fake_whatsapp)
    await GuardianOtpService.verify_admission_otp(
        session, admission_id=admission_id, code=code, actor_id="u-1"
    )
    result = await WorkflowEngine.act(
        instance_id=instance_id, action="approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    assert result["state"] == "approved"


@pytest.mark.asyncio
async def test_approve_not_blocked_when_institution_does_not_require_otp(session, fake_whatsapp):
    """Default (setting off): legacy approval behaviour is unchanged."""
    from app.modules.admissions.service import AdmissionService
    from tests.workflow.test_admission_spine import CAPS, _seed_verified_documents

    await _seed_flow(session)
    await _seed_institution(session)
    admission_id = await _admission_at_fee_selected(session)
    await _seed_verified_documents(session, admission_id)
    await session.commit()

    readiness = await AdmissionService.enrolment_readiness(session, admission_id)
    phone_check = next(c for c in readiness["checks"] if c["key"] == "phone_verified")
    assert phone_check["required"] is False

    approved = await AdmissionService.act(
        admission_id, "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    assert approved["state"] == "approved"


@pytest.mark.asyncio
async def test_nested_guardian_phone_stamp_consumed_on_create(session, fake_whatsapp):
    """A verified phone supplied only via guardians[].mobile_phone stamps."""
    from app.modules.admissions.service import AdmissionService
    from app.services.guardian_otp import GuardianOtpService

    await _seed_flow(session)
    await GuardianOtpService.send_guardian_otp(session, phone="9000000099")
    await session.commit()
    code = _code_from(fake_whatsapp)
    await GuardianOtpService.verify_guardian_otp(session, phone="9000000099", code=code)

    enquiry = await AdmissionService.create_enquiry(
        {
            "student_name": "Nested Guardian",
            "guardians": [
                {
                    "name": "Nested Parent",
                    "relation": "Mother",
                    "mobile_phone": "9000000099",
                    "is_primary": True,
                }
            ],
        },
        created_by="u-1",
        session=session,
    )
    detail = await AdmissionService.get(session, enquiry["id"])
    assert detail["guardian_phone"] == "9000000099"
    assert detail["guardian_phone_verified_at"] is not None
    assert detail["guardian_phone_verified_by"] == "u-1"


@pytest.mark.asyncio
async def test_failure_lockout_blocks_reissue_after_five_bad_attempts(session, fake_whatsapp):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.models.phone_otp import PhoneOtpChallenge
    from app.services.guardian_otp import GuardianOtpService, OtpError

    await GuardianOtpService.send_guardian_otp(session, phone="9000000099")
    await session.commit()
    code = _code_from(fake_whatsapp)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        with pytest.raises(OtpError):
            await GuardianOtpService.verify_guardian_otp(
                session, phone="9000000099", code=wrong
            )
    # Even the correct code is now refused on the exhausted challenge.
    with pytest.raises(OtpError, match="Too many incorrect attempts"):
        await GuardianOtpService.verify_guardian_otp(
            session, phone="9000000099", code=code
        )
    # Backdate creation past the resend cooldown so the lockout (not the
    # cooldown) is what refuses the next issuance.
    row = (await session.execute(select(PhoneOtpChallenge))).scalar_one()
    row.created_at = datetime.now(UTC) - timedelta(minutes=2)
    await session.flush()
    with pytest.raises(OtpError, match="Too many incorrect attempts"):
        await GuardianOtpService.send_guardian_otp(session, phone="9000000099")


@pytest.mark.asyncio
async def test_per_admission_send_cap(session, fake_whatsapp):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import desc, select

    from app.models.phone_otp import PhoneOtpChallenge
    from app.services.guardian_otp import GuardianOtpService, OtpError

    await _seed_flow(session)
    await _seed_institution(session)
    admission_id = await _admission_at_fee_selected(session)

    for _ in range(3):
        await GuardianOtpService.send_admission_otp(
            session, admission_id=admission_id, actor_id="u-1"
        )
        await session.commit()
        # Backdate the just-issued challenge past the resend cooldown.
        latest = (
            await session.execute(
                select(PhoneOtpChallenge).order_by(desc(PhoneOtpChallenge.created_at))
            )
        ).scalars().first()
        latest.created_at = datetime.now(UTC) - timedelta(seconds=61)
        await session.flush()

    with pytest.raises(OtpError, match="Too many codes requested for this admission"):
        await GuardianOtpService.send_admission_otp(
            session, admission_id=admission_id, actor_id="u-1"
        )


@pytest.mark.asyncio
async def test_duplicate_approve_and_capability_denied(session, fake_whatsapp):
    from sqlalchemy import select

    from app.core.workflow import CapabilityDeniedError, IllegalTransitionError, WorkflowEngine
    from app.models.admission import Admission
    from app.modules.admissions.service import AdmissionService
    from app.services.guardian_otp import GuardianOtpService
    from tests.workflow.test_admission_spine import CAPS, _seed_verified_documents

    await _seed_flow(session)
    await _seed_institution(session)
    await _require_guardian_otp(session)
    admission_id = await _admission_at_fee_selected(session)
    await _seed_verified_documents(session, admission_id)
    await GuardianOtpService.send_admission_otp(
        session, admission_id=admission_id, actor_id="u-1"
    )
    await session.commit()
    code = _code_from(fake_whatsapp)
    await GuardianOtpService.verify_admission_otp(
        session, admission_id=admission_id, code=code, actor_id="u-1"
    )
    await session.commit()
    admission = (
        await session.execute(select(Admission).where(Admission.id == admission_id))
    ).scalar_one()
    instance_id = admission.workflow_instance_id

    # Generic workflow approve without the capability is denied even when verified.
    with pytest.raises(CapabilityDeniedError):
        await WorkflowEngine.act(
            instance_id=instance_id, action="approve", actor_id="u-1",
            actor_capabilities=[], session=session,
        )
    await session.rollback()

    approved = await AdmissionService.act(
        admission_id, "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    assert approved["state"] == "approved"
    welcomes = [t for _jid, t in fake_whatsapp if "Admission Approved" in t]
    assert len(welcomes) == 1

    # Second approval is an illegal transition and sends no second welcome.
    with pytest.raises(IllegalTransitionError):
        await AdmissionService.act(
            admission_id, "approve", actor_id="u-1",
            actor_capabilities=CAPS, session=session,
        )
    welcomes_after = [t for _jid, t in fake_whatsapp if "Admission Approved" in t]
    assert len(welcomes_after) == 1


@pytest.mark.asyncio
async def test_cross_tenant_admission_otp_is_not_found(session, fake_whatsapp):
    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.services.guardian_otp import GuardianOtpService, OtpNotFoundError

    await _seed_flow(session)
    await _seed_institution(session)
    admission_id = await _admission_at_fee_selected(session)
    await session.commit()

    set_tenant_context(TenantContext(tenant_id="tenant_b", user_id="u-9", role="admin"))
    with pytest.raises(OtpNotFoundError):
        await GuardianOtpService.send_admission_otp(
            session, admission_id=admission_id, actor_id="u-9"
        )
