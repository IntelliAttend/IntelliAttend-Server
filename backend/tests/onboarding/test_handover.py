"""One-time handover service tests."""

from __future__ import annotations

from datetime import UTC, date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.institution import Institution
from app.models.institution_module import InstitutionModule
from app.models.tenant_handover import TenantHandover
from app.services.admin.board_admin_service import BoardAdminService
from app.services.onboarding.gate_validator import (
    AssetDigestRef,
    ChannelAttestationPayload,
    CommsGatePayload,
    ComplianceGatePayload,
    ConsentNoticePayload,
    DomainConfigPayload,
    FeeFirmPayload,
    FinancialGatePayload,
    FinancialPoliciesPayload,
    GovernanceGatePayload,
    GovtCodesPayload,
    GrievanceOfficerPayload,
    LegalGatePayload,
    OnboardingAssetsPayload,
    OnboardingGatesPayload,
    OwnerContactPayload,
    RetentionPolicyPayload,
    SignatoryPayload,
    SmsDltConfigPayload,
    StartingCounterPayload,
    WabaConfigPayload,
)
from app.services.onboarding.onboarding_service import (
    OnboardingNotLockedError,
    handover_onboarding,
    publish_onboarding,
)

TODAY = date(2026, 1, 1)
SHA = "a" * 64
AWARE = datetime(2025, 12, 1, tzinfo=UTC)


@pytest.fixture
def firebase_stub(monkeypatch):
    import firebase_admin

    monkeypatch.setattr(
        firebase_admin.auth, "create_user",
        lambda **kwargs: SimpleNamespace(uid="fb-handover-uid"),
        raising=False,
    )
    monkeypatch.setattr(BoardAdminService, "_generate_temp_password", lambda: "TempPass123!")
    monkeypatch.setattr(BoardAdminService, "_verify_firebase_credentials", lambda *a: True)


def _asset(name: str) -> AssetDigestRef:
    return AssetDigestRef(storage_key=f"onboarding/{name}", sha256=SHA)


def _gates() -> OnboardingGatesPayload:
    legal = LegalGatePayload(
        entity_type="trust", legal_name="Trust", registration_no="REG",
        pan="ABCDE1234F",
        govt_codes=GovtCodesPayload(
            udise_plus="U1", board_name="CBSE", board_affiliation_no="A1",
            school_code="S1", state_recognition_no="R1",
        ),
        signatory=SignatoryPayload(
            name="Signer", designation="Principal", signature_asset=_asset("sign")
        ),
        assets=OnboardingAssetsPayload(
            logo=_asset("logo"), letterhead=_asset("letterhead"), seal=_asset("seal")
        ),
    )
    compliance = ComplianceGatePayload(
        msa_ref=_asset("msa"), order_form_ref=_asset("order"), dpa_ref=_asset("dpa"),
        dpa_accepted=True, dpa_signatory="Chair", dpa_accepted_at=AWARE,
        grievance_officer=GrievanceOfficerPayload(
            name="Officer", email="g@example.com", phone="9876543210",
            address="Address", sla_days=90,
        ),
        notices_by_lang={
            "en": ConsentNoticePayload(version="v1", body_text="Notice"),
            "te": ConsentNoticePayload(version="v1", body_text="Notice"),
        },
        retention=RetentionPolicyPayload(
            processing_logs=1, financial_tax=8, contracts=8, academic_tc="permanent"
        ),
    )
    financial = FinancialGatePayload(
        firms=(
            FeeFirmPayload(code="TUITION", name="Tuition", taxable=False),
            FeeFirmPayload(code="TRANSPORT", name="Transport", taxable=True, gstin="27AAPFU0939F1ZV"),
        ),
        default_gstin="27AAPFU0939F1ZV",
        counters=tuple(
            StartingCounterPayload(
                series_key=key, last_used=0 if key == "application" else 450,
                prefix={"application": "APP", "admission": "ADM",
                        "fee_receipt": "RCPT", "certificate": "CERT"}[key],
            )
            for key in ("application", "admission", "fee_receipt", "certificate")
        ),
        policies=FinancialPoliciesPayload(
            fiscal_year_start_month=4, late_fee_rule="rule",
            concession_ceiling=Decimal("1000"), refund_policy="policy",
        ),
    )
    comms = CommsGatePayload(
        domain=DomainConfigPayload(
            mode="platform_subdomain",
            attestation=ChannelAttestationPayload(
                status="not_applicable", verification_mode="operator_attested",
                verified_by="operator", verified_at=AWARE, evidence_ref="x",
            ),
        ),
        email_mode="platform_default",
        sms=SmsDltConfigPayload(enabled=False, sms_disabled_attested=True),
        waba=WabaConfigPayload(enabled=False),
    )
    governance = GovernanceGatePayload(
        academic_owner=OwnerContactPayload(name="A", email="a@school.edu"),
        accounts_owner=OwnerContactPayload(name="B", email="b@school.edu"),
        attested_by="platform", attested_at=AWARE,
    )
    return OnboardingGatesPayload(
        legal=legal, compliance=compliance, financial=financial,
        comms=comms, governance=governance,
    )


async def _tenant(session, slug: str) -> Institution:
    row = Institution(
        id=slug, name="Tenant", slug=slug, status="provisioning",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="",
        display_name="", country="IN", fiscal_year_start_month=4,
        progression_rule="annual_grade", entitlement_version=1,
    )
    session.add(row)
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_handover_is_one_time_and_replay_never_returns_password(db_session, firebase_stub):
    inst = await _tenant(db_session, "handover-ok")
    await publish_onboarding(
        db_session, institution_id=inst.id, gates=_gates(), archetype="k12_school",
        state="Telangana", today=TODAY, reason="publish",
        actor_id="operator", actor_email=None,
    )
    first = await handover_onboarding(
        db_session, institution_id=inst.id, operator_name="Primary Admin",
        operator_email="admin@school.edu", actor_id="operator", actor_email=None,
    )
    assert first.already_handed_over is False
    assert first.temporary_password == "TempPass123!"
    assert first.payload_sha256_ref == first.payload_sha256_ref
    rows = (await db_session.execute(
        select(TenantHandover).where(TenantHandover.institution_id == inst.id)
    )).scalars().all()
    assert len(rows) == 1
    await db_session.refresh(inst)
    assert inst.status == "configuring"
    modules = (await db_session.execute(
        select(InstitutionModule.module_code).where(
            InstitutionModule.institution_id == inst.id, InstitutionModule.enabled.is_(True)
        )
    )).scalars().all()
<<<<<<< HEAD
    assert "admin_console" in modules
    assert "fees" not in modules
=======
    assert modules == [], "handover must never silently activate modules"
>>>>>>> ba250532 (feat(p0): zero-optional provisioning, module gating, and governance fixes)

    replay = await handover_onboarding(
        db_session, institution_id=inst.id, operator_name="Primary Admin",
        operator_email="admin@school.edu", actor_id="operator", actor_email=None,
    )
    assert replay.already_handed_over is True
    assert replay.temporary_password is None
    assert "temporary_password" not in replay.replay()


@pytest.mark.asyncio
async def test_handover_requires_locked_snapshot(db_session, firebase_stub):
    inst = await _tenant(db_session, "handover-unlocked")
    with pytest.raises(OnboardingNotLockedError):
        await handover_onboarding(
            db_session, institution_id=inst.id, operator_name="Admin",
            operator_email="admin@school.edu", actor_id="operator", actor_email=None,
        )
