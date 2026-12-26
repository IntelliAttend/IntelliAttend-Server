"""Employee module QA regression suite (Principal QA audit, Stage 1 evidence).

Service-level tests on in-memory SQLite mirroring tests/workflow/test_guardian_otp.py:
tenant context fixture, Base.metadata.create_all, QA_TEST_ fixtures only.
Covers: identity generation + system DOJ, duplicate mobile, invalid department
rejection with no persisted row, lifecycle guards + history, salary validation
and PF/ESI/Net/CTC estimation, honest unlinked attendance, masters uniqueness,
and Aadhaar non-exposure in to_out.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.employee import Employee
from app.services.employee_service import EmployeeService

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-qa-admin", role="admin"))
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
        # No Institution row needed: tenant identity comes from TenantContext
        # (same pattern as test_admission_spine) and SQLite FK enforcement is off.
        yield s
    await engine.dispose()


@pytest.fixture
def service() -> EmployeeService:
    return EmployeeService()


async def _create(service: EmployeeService, session: AsyncSession, **overrides) -> Employee:
    data = {
        "first_name": "QA_TEST_Flow",
        "last_name": "One",
        "mobile_number": "9800000001",
        "personal_email": "qa.flow@example.com",
    }
    data.update(overrides)
    row = await service.create(session, data, actor_id="u-qa-admin")
    await session.commit()
    return row


@pytest.mark.asyncio
async def test_create_generates_code_email_and_system_doj(session, service):
    from datetime import date

    from app.core.time import utc_now

    row = await _create(service, session, date_of_joining="1999-01-01")
    assert row.employee_code.startswith("EMP")
    assert row.official_email and "@" in row.official_email
    # Client-supplied DOJ is ignored; enrollment date is system-generated.
    assert row.date_of_joining == utc_now().date()
    assert row.date_of_joining != date(1999, 1, 1)
    assert row.status == "draft" and row.is_active is True


@pytest.mark.asyncio
async def test_duplicate_mobile_rejected_409(session, service):
    await _create(service, session)
    with pytest.raises(HTTPException) as exc:
        await _create(service, session, first_name="QA_TEST_Dup")
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_invalid_department_422_and_no_row_persisted(session, service):
    with pytest.raises(HTTPException) as exc:
        await _create(service, session, mobile_number="9800000091", department_id="no-such-dept")
    assert exc.value.status_code == 422
    count = (
        await session.execute(select(func.count()).select_from(Employee).where(Employee.mobile_number == "9800000091"))
    ).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_lifecycle_guards_and_history(session, service):
    row = await _create(service, session)
    deactivated = await service.set_active(session, row.id, active=False, actor_id="u-qa-admin", reason="QA_TEST check")
    await session.commit()
    assert deactivated.is_active is False and deactivated.status == "inactive"

    with pytest.raises(HTTPException) as exc:
        await service.set_active(session, row.id, active=False, actor_id="u-qa-admin", reason="again")
    assert exc.value.status_code == 409

    reactivated = await service.set_active(session, row.id, active=True, actor_id="u-qa-admin", reason=None)
    await session.commit()
    assert reactivated.is_active is True

    with pytest.raises(HTTPException) as exc:
        await service.set_active(session, row.id, active=True, actor_id="u-qa-admin", reason=None)
    assert exc.value.status_code == 409

    events = await service.history(session, row.id)
    types = [e.event_type for e in events]
    assert "ENROLLED" in types and "DEACTIVATED" in types and "REACTIVATED" in types


@pytest.mark.asyncio
async def test_salary_negative_rejected_and_estimates(session, service):
    row = await _create(service, session)
    with pytest.raises(HTTPException) as exc:
        await service.set_salary(
            session, row.id,
            {"effective_from": "2026-04-01", "currency": "INR", "components": {"basic": -100}},
            actor_id="u-qa-admin",
        )
    assert exc.value.status_code == 422

    await service.upsert_statutory_config(
        session,
        {
            "effective_from": "2026-04-01", "pf_rate_percent": 12, "pf_wage_ceiling": 15000,
            "pf_basis": "basic", "esi_wage_ceiling": 21000,
            "esi_employee_rate_percent": 0.75, "esi_employer_rate_percent": 3.25,
        },
        actor_id="u-qa-admin",
    )
    await session.commit()

    result = await service.set_salary(
        session, row.id,
        {
            "effective_from": "2026-04-01", "currency": "INR",
            "components": {"basic": 30000, "hra": 12000},
            "deductions": {"professional_tax": 200},
        },
        actor_id="u-qa-admin",
    )
    await session.commit()
    assert result["current"]["gross"] == 42000
    est = result["estimate"]
    assert est["pf_employee"] == 1800 and est["pf_employer"] == 1800  # capped at 15000 wage
    assert est["esi_eligible"] is False  # gross 42000 > ceiling 21000
    assert est["net_estimate"] == 42000 - 1800 - 0 - 200
    assert est["ctc_monthly"] == 42000 + 1800 + 0


@pytest.mark.asyncio
async def test_attendance_unlinked_is_honest(session, service):
    row = await _create(service, session)
    summary = await service.attendance_summary(session, row.id)
    assert summary["linked"] is False
    assert summary["sessions_conducted_total"] == 0
    assert "not linked" in (summary["message"] or "")


@pytest.mark.asyncio
async def test_masters_duplicate_rejected(session, service):
    await service.create_master_option(session, kind="designation", value="QA_TEST_Professor", actor_id="u-qa-admin")
    await session.commit()
    with pytest.raises(HTTPException) as exc:
        await service.create_master_option(session, kind="designation", value="QA_TEST_Professor", actor_id="u-qa-admin")
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_to_out_never_exposes_aadhaar_secrets(session, service):
    row = await _create(service, session, aadhaar_number="123456789012")
    out = service.to_out(row)
    assert "aadhaar_hash" not in out
    assert "aadhaar_encrypted" not in out
    assert out["aadhaar_last4"] == "9012"


@pytest.mark.asyncio
async def test_d3_to_out_omits_raw_mobile(session, service):
    row = await _create(service, session)
    out = service.to_out(row)
    assert "mobile_number" not in out
    assert out["mobile_masked"] and out["mobile_masked"].endswith("0001")


def test_d5_invite_sender_removed():
    # The old WhatsApp/email invite sender stays removed; onboarding links are
    # minted by create_onboarding_invitation (link version, no channel sends).
    svc = EmployeeService()
    assert not hasattr(svc, "send_onboarding_invite")
    assert hasattr(svc, "create_onboarding_invitation")
    assert hasattr(svc, "build_onboarding_url")
    assert not hasattr(svc, "assisted_submit")
    assert not hasattr(svc, "upload_assisted_file")


@pytest.mark.asyncio
async def test_link_creation_persists_invitation_and_marks_invited(session, service):
    from app.models.employee import EmployeeOnboardingInvitation

    row = await _create(service, session, mobile_number="9800000030")
    result = await service.create_onboarding_invitation(session, row.id, actor_id="u-qa-admin")
    await session.commit()
    assert "/o/" in result["onboarding_url"]
    assert len(result["onboarding_url"].rstrip("/").rsplit("/o/", 1)[-1]) == 24
    assert result["invitation_id"]
    stored = (await session.execute(select(EmployeeOnboardingInvitation).where(EmployeeOnboardingInvitation.employee_id == row.id))).scalars().all()
    assert len(stored) == 1
    assert stored[0].token_hash and stored[0].used_at is None
    await session.refresh(row)
    assert row.onboarding_status == "invited"
    # Short tap-to-open code resolves to the same employee.
    short_code = result["onboarding_url"].rstrip("/").rsplit("/o/", 1)[-1]
    resolved = await service.resolve_public_invite(session, short_code)
    assert resolved.id == row.id
    events = await service.history(session, row.id)
    assert "INVITED" in [e.event_type for e in events]

    # Already-submitted employees cannot get a fresh link.
    row.onboarding_status = "submitted"
    await session.commit()
    with pytest.raises(HTTPException) as exc:
        await service.create_onboarding_invitation(session, row.id, actor_id="u-qa-admin")
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_onboarding_link_auto_sends_to_verified_mobile(session, service, monkeypatch):
    """Link minting auto-sends WhatsApp to a verified mobile; unverified is
    skipped honestly and a gateway failure never fails the invitation."""
    import app.services.employee_service as svc_mod
    from app.core.config import settings
    from app.models.employee import EmployeeOnboardingInvitation

    calls: list[tuple] = []

    async def fake_send(jid, text, *, idempotency_key=None):
        calls.append((jid, text, idempotency_key))
        return {"messageId": "qa-msg-1"}

    monkeypatch.setattr(svc_mod, "send_text", fake_send)
    monkeypatch.setattr(settings, "OPENWA_ENABLED", True)
    monkeypatch.setattr(settings, "GUARDIAN_OTP_WHATSAPP_ENABLED", True)

    row = await _create(service, session, mobile_number="9800000080")
    # Unverified mobile: no auto-send, invitation still minted.
    res = await service.create_onboarding_invitation(session, row.id, actor_id="u-qa-admin")
    await session.commit()
    assert res["whatsapp_status"] == "skipped_unverified"
    assert res["whatsapp_masked_phone"] == "***0080"
    assert calls == []
    # Click-to-open wa.me deep link is still available for manual sending.
    assert res["whatsapp_open_url"] and res["whatsapp_open_url"].startswith("https://wa.me/91")

    # Verified mobile: link auto-sent to the employee number.
    await service.assisted_verify(session, row.id, actor_id="u-qa-admin", reason="QA")
    await session.commit()
    res2 = await service.create_onboarding_invitation(session, row.id, actor_id="u-qa-admin")
    await session.commit()
    assert res2["whatsapp_status"] == "accepted"
    assert len(calls) == 1
    assert "9800000080" in calls[0][0]
    assert res2["onboarding_url"] in calls[0][1]
    assert calls[0][2] == f"employee-onboarding-{res2['invitation_id']}"
    assert res2["whatsapp_open_url"].startswith("https://wa.me/919800000080?text=")
    assert "%2Fo%2F" in res2["whatsapp_open_url"]

    # Gateway failure: invitation still created and returned.
    async def failing_send(jid, text, *, idempotency_key=None):
        return None

    async def fake_session_status():
        return {"ready": True, "status": "connected"}

    monkeypatch.setattr(svc_mod, "send_text", failing_send)
    monkeypatch.setattr(svc_mod, "get_session_status", fake_session_status)
    res3 = await service.create_onboarding_invitation(session, row.id, actor_id="u-qa-admin")
    await session.commit()
    assert res3["whatsapp_status"] == "failed"
    stored = (await session.execute(select(EmployeeOnboardingInvitation).where(EmployeeOnboardingInvitation.employee_id == row.id))).scalars().all()
    assert len(stored) == 3


@pytest.mark.asyncio
async def test_submitted_onboarding_reopenable_for_edit_until_approved(session, service, monkeypatch):
    """After submitting, the employee can reopen the same link and edit +
    resubmit while awaiting approval; approval locks the link again."""
    import app.services.employee_service as svc_mod
    from app.core.config import settings

    async def fake_send(jid, text, *, idempotency_key=None):
        return {"messageId": "qa-msg-2"}

    monkeypatch.setattr(svc_mod, "send_text", fake_send)
    monkeypatch.setattr(settings, "OPENWA_ENABLED", True)
    monkeypatch.setattr(settings, "GUARDIAN_OTP_WHATSAPP_ENABLED", True)

    row = await _create(service, session, mobile_number="9800000090")
    await service.assisted_verify(session, row.id, actor_id="u-qa-admin", reason="QA")
    await session.commit()
    res = await service.create_onboarding_invitation(session, row.id, actor_id="u-qa-admin")
    await session.commit()
    short = res["onboarding_url"].rstrip("/").rsplit("/o/", 1)[-1]

    payload = {
        "dob": "1990-05-15", "gender": "Male",
        "address_line1": "QA Road", "city": "Hyderabad", "state_name": "Telangana",
        "qualifications": [{"qualification": "QA_TEST_Degree", "institution": "QA Univ", "year": "2012"}],
        "emergency_contacts": [{"name": "QA Kin", "relationship": "Parent", "phone": "9000000095"}],
        "documents": [
            {"name": "aadhaar.pdf", "storage_key": f"employees/{TENANT_ID}/{row.id}/document/aadhaar.pdf", "kind": "document", "doc_type": "id_proof"},
            {"name": "address-proof.pdf", "storage_key": f"employees/{TENANT_ID}/{row.id}/document/address.pdf", "kind": "document", "doc_type": "address_proof"},
            {"name": "degree-certificate.pdf", "storage_key": f"employees/{TENANT_ID}/{row.id}/document/degree.pdf", "kind": "document", "doc_type": "qualification_certificate"},
        ],
        "declaration_accepted": True,
    }
    # Mandatory supporting document: submitting without any upload is refused
    # and leaves the employee unsubmitted (regression for the missed-document
    # loophole).
    without_docs = {k: v for k, v in payload.items() if k != "documents"}
    with pytest.raises(HTTPException) as exc:
        await service.submit_public_onboarding(session, short, dict(without_docs))
    assert exc.value.status_code == 422
    await session.refresh(row)
    assert row.onboarding_status != "submitted"

    # Per-page completeness gate: docs present but qualification incomplete
    # (missing 4-digit year) is also refused.
    incomplete_qual = {**payload, "qualifications": [{"qualification": "QA_TEST_Degree", "institution": "QA Univ", "year": "20a12"}]}
    with pytest.raises(HTTPException) as exc:
        await service.submit_public_onboarding(session, short, dict(incomplete_qual))
    assert exc.value.status_code == 422
    await session.refresh(row)
    assert row.onboarding_status != "submitted"

    await service.submit_public_onboarding(session, short, dict(payload))
    await session.commit()
    await session.refresh(row)
    assert row.onboarding_status == "submitted"

    # Reopen + edit + resubmit while submitted.
    resolved = await service.resolve_public_invite(session, short)
    assert resolved.id == row.id
    await service.submit_public_onboarding(session, short, {**payload, "city": "Warangal"})
    await session.commit()
    await session.refresh(row)
    assert row.city == "Warangal"
    assert row.onboarding_status == "submitted"

    # Approval locks editing again.
    await service.review_onboarding(session, row.id, approve=True, actor_id="u-qa-admin", reason=None)
    await session.commit()
    with pytest.raises(HTTPException) as exc:
        await service.resolve_public_invite(session, short)
    assert exc.value.status_code == 403


def test_d9_invalid_and_expired_tokens_are_403():
    from datetime import timedelta

    from fastapi import HTTPException as FE

    from app.core.time import utc_now
    from app.services.employee_service import _sign, _unsign

    # Tampered signature
    good = _sign({"purpose": "employee_onboarding", "employee_id": "x", "institution_id": TENANT_ID, "phone": "9800000001", "exp": (utc_now() + timedelta(days=1)).isoformat()})
    tampered = good[:-2] + ("aa" if good[-2:] != "aa" else "bb")
    with pytest.raises(FE) as exc:
        _unsign(tampered)
    assert exc.value.status_code == 403

    # Expired
    expired = _sign({"purpose": "employee_onboarding", "employee_id": "x", "institution_id": TENANT_ID, "phone": "9800000001", "exp": (utc_now() - timedelta(days=1)).isoformat()})
    with pytest.raises(FE) as exc:
        _unsign(expired)
    assert exc.value.status_code == 403
    assert "expired" in exc.value.detail.lower()

    # Malformed shape must be a clean 403, never a 500 (live-caught in Stage 2).
    for bad in ("bogus.tokenvalue", "no-dot-at-all", ""):
        with pytest.raises(FE) as exc:
            _unsign(bad)
        assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_d10_org_diff_excludes_legacy_fields(session, service):
    row = await _create(service, session, designation="QA_TEST_Junior")
    await service.update(session, row.id, {"designation": "QA_TEST_Senior", "branch_group": "QA_LEGACY_GROUP"}, actor_id="u-qa-admin")
    await session.commit()
    events = await service.history(session, row.id)
    org = [e for e in events if e.event_type == "ORG_CHANGED"]
    assert org, "expected an ORG_CHANGED event"
    for payload in (org[-1].before_state or {}, org[-1].after_state or {}):
        assert "branch_group" not in payload
        assert "hierarchy" not in payload
    assert (org[-1].after_state or {}).get("designation") == "QA_TEST_Senior"


async def _seed_user(session: AsyncSession, user_id: str, institution_id: str, email: str, name: str) -> None:
    from app.models.user import User

    session.add(User(id=user_id, institution_id=institution_id, email=email, name=name, role="faculty"))
    await session.commit()


@pytest.mark.asyncio
async def test_d4_link_unlink_cycle_and_attendance_flip(session, service):
    from datetime import date

    from app.models.leave_request import LeaveRequest

    emp_a = await _create(service, session)  # mobile 9800000001
    emp_b = await _create(service, session, first_name="QA_TEST_B", mobile_number="9800000002")
    await _seed_user(session, "qa-link-user-1", TENANT_ID, "qa.link@example.com", "QA_TEST Link User")
    await _seed_user(session, "qa-link-user-other", "other-tenant", "qa.other@example.com", "QA_TEST Other Tenant")

    # Before linking: honest unlinked summary.
    before = await service.attendance_summary(session, emp_a.id)
    assert before["linked"] is False

    # Valid link -> attendance flips to linked (derived counts follow the user).
    linked = await service.link_user(session, emp_a.id, "qa-link-user-1", actor_id="u-qa-admin")
    await session.commit()
    assert linked.user_id == "qa-link-user-1"
    session.add(LeaveRequest(
        id="qa-leave-1", institution_id=TENANT_ID, faculty_id="qa-link-user-1",
        applicant_type="faculty", leave_type="SL", from_date=date(2026, 12, 1), to_date=date(2026, 12, 2),
        days=2, reason="QA_TEST leave", status="approved",
    ))
    await session.commit()
    after = await service.attendance_summary(session, emp_a.id)
    assert after["linked"] is True
    assert after["leaves_total"] == 1
    assert after["leave_days_by_status"] == {"approved": 2}

    # Duplicate link: same user to a second employee -> 409.
    with pytest.raises(HTTPException) as exc:
        await service.link_user(session, emp_b.id, "qa-link-user-1", actor_id="u-qa-admin")
    assert exc.value.status_code == 409

    # Cross-tenant user -> 404 (existence never leaked).
    with pytest.raises(HTTPException) as exc:
        await service.link_user(session, emp_b.id, "qa-link-user-other", actor_id="u-qa-admin")
    assert exc.value.status_code == 404

    # Nonexistent user -> 404 as well.
    with pytest.raises(HTTPException) as exc:
        await service.link_user(session, emp_b.id, "qa-does-not-exist", actor_id="u-qa-admin")
    assert exc.value.status_code == 404

    # Unlink -> flips back; source leave rows untouched.
    unlinked = await service.unlink_user(session, emp_a.id, actor_id="u-qa-admin")
    await session.commit()
    assert unlinked.user_id is None
    after_unlink = await service.attendance_summary(session, emp_a.id)
    assert after_unlink["linked"] is False
    leave_count = (await session.execute(select(func.count()).select_from(LeaveRequest))).scalar_one()
    assert leave_count == 1

    # Second unlink -> 409.
    with pytest.raises(HTTPException) as exc:
        await service.unlink_user(session, emp_a.id, actor_id="u-qa-admin")
    assert exc.value.status_code == 409

    # History records both transitions with before/after.
    events = await service.history(session, emp_a.id)
    types = [e.event_type for e in events]
    assert "USER_LINKED" in types and "USER_UNLINKED" in types
    link_ev = next(e for e in events if e.event_type == "USER_LINKED")
    assert (link_ev.after_state or {}).get("user_id") == "qa-link-user-1"


@pytest.mark.asyncio
async def test_onboarding_progress_from_profile_sections(session, service):
    row = await _create(service, session, mobile_number="9800000060")
    pct, tabs = service.onboarding_progress(row)
    assert pct == 0 and not any(tabs.values())

    await service.update(
        session, row.id,
        {
            "dob": "1990-05-15", "gender": "Male",
            "address_line1": "QA Road", "city": "Hyderabad", "state_name": "Telangana",
            "qualifications": [{"qualification": "QA_TEST_Degree"}],
            "emergency_contacts": [{"name": "QA Kin", "relationship": "Parent", "phone": "9800000061"}],
            "skills": {"can_drive": True},
            "documents": [{"name": "qa.pdf", "storage_key": "employees/x/qa.pdf", "kind": "document"}],
            "photo_url": "employees/x/photo.jpg",
        },
        actor_id="u-qa-admin",
    )
    await session.commit()
    await session.refresh(row)
    await service.assisted_verify(session, row.id, actor_id="u-qa-admin", reason="QA identity check")
    await session.commit()
    await session.refresh(row)
    pct, tabs = service.onboarding_progress(row)
    assert tabs == {
        "identity": True,
        "personal": True, "address": True, "qualifications": True,
        "emergency": True, "skills": True, "documents": True, "photo": True,
    }
    assert pct == 100
    out = service.to_out(row)
    assert out["onboarding_progress"] == 100
    assert out["onboarding_tabs"]["skills"] is True


@pytest.mark.asyncio
async def test_review_only_from_submitted(session, service):
    """Operational workflow guard (mirrors admissions transitions): review
    actions are only valid from the submitted state."""
    row = await _create(service, session, mobile_number="9800000070")
    for approve in (True, False):
        with pytest.raises(HTTPException) as exc:
            await service.review_onboarding(session, row.id, approve=approve, actor_id="u-qa-admin", reason=None)
        assert exc.value.status_code == 409

    row.onboarding_status = "submitted"
    await session.commit()
    approved = await service.review_onboarding(session, row.id, approve=True, actor_id="u-qa-admin", reason=None)
    await session.commit()
    assert approved.onboarding_status == "approved" and approved.status == "active"

    # Approved is terminal for review actions.
    with pytest.raises(HTTPException) as exc:
        await service.review_onboarding(session, row.id, approve=False, actor_id="u-qa-admin", reason=None)
    assert exc.value.status_code == 409
