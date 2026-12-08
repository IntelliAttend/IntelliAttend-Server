"""Publish service: locked snapshot, operational projection and lifecycle."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.document_series import DocumentSeries
from app.models.institution_setting import InstitutionSetting
from app.models.institution import Institution
from app.models.tenant_onboarding_record import TenantOnboardingRecord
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
    VaultSecretRef,
    WabaConfigPayload,
)
from app.services.onboarding.onboarding_service import (
    GatesNotClearedError,
    publish_onboarding,
)

TODAY = date(2026, 1, 1)
SHA = "a" * 64
AWARE = datetime(2025, 12, 1, tzinfo=timezone.utc)


def _asset(name: str) -> AssetDigestRef:
    return AssetDigestRef(storage_key=f"onboarding/{name}", sha256=SHA)


def _gates(*, bad_pan: bool = False) -> OnboardingGatesPayload:
    legal = LegalGatePayload(
        entity_type="trust", legal_name="Publish Trust", registration_no="REG-1",
        pan="bad" if bad_pan else "ABCDE1234F",
        govt_codes=GovtCodesPayload(**_legal_codes()),
        signatory=SignatoryPayload(**_signatory()),
        assets=_assets(),
    )
    compliance = ComplianceGatePayload(
        msa_ref=_asset("msa"), order_form_ref=_asset("order"), dpa_ref=_asset("dpa"),
        dpa_accepted=True, dpa_signatory="Chairman", dpa_accepted_at=AWARE,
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
    counters = tuple(
        StartingCounterPayload(
            series_key=key, last_used=0 if key == "application" else 450,
            prefix={"application": "APP", "admission": "ADM",
                    "fee_receipt": "RCPT", "certificate": "CERT"}[key],
        )
        for key in ("application", "admission", "fee_receipt", "certificate")
    )
    financial = FinancialGatePayload(
        firms=(
            FeeFirmPayload(code="TUITION", name="Tuition", taxable=False),
            FeeFirmPayload(code="TRANSPORT", name="Transport", taxable=True, gstin="27AAPFU0939F1ZV"),
        ),
        default_gstin="27AAPFU0939F1ZV",
        counters=counters,
        policies=FinancialPoliciesPayload(
            fiscal_year_start_month=4, late_fee_rule="rule",
            concession_ceiling=Decimal("50000"), refund_policy="policy",
        ),
    )
    comms = CommsGatePayload(
        domain=DomainConfigPayload(
            mode="platform_subdomain", host=None,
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


def _legal_codes() -> dict:
    return {
        "udise_plus": "UDISE1", "board_name": "CBSE",
        "board_affiliation_no": "AFF1", "school_code": "SCH1",
        "state_recognition_no": "REC1",
    }


def _signatory() -> dict:
    return {"name": "Signer", "designation": "Principal", "signature_asset": _asset("sign")}


def _assets() -> OnboardingAssetsPayload:
    return OnboardingAssetsPayload(
        logo=_asset("logo"), letterhead=_asset("letterhead"), seal=_asset("seal")
    )


async def _tenant(session, institution_id: str) -> Institution:
    row = Institution(
        id=institution_id, name="Publish Tenant", slug=institution_id,
        status="provisioning", timezone="Asia/Kolkata", isolation_mode="pool",
        legal_name="", display_name="", country="IN", fiscal_year_start_month=4,
        progression_rule="annual_grade", entitlement_version=1,
    )
    session.add(row)
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_publish_appends_snapshot_projects_and_validates(db_session):
    inst = await _tenant(db_session, "publish-ok")
    result = await publish_onboarding(
        db_session, institution_id=inst.id, gates=_gates(), archetype="k12_school",
        state="Telangana", today=TODAY, reason="test publish",
        actor_id="operator", actor_email="op@example.com",
    )
    assert result.status == "validating"
    record = await db_session.get(TenantOnboardingRecord, result.onboarding_record_id)
    assert record is not None and record.payload_sha256 == result.payload_sha256
    settings = {
        row.key: row.value
        for row in (await db_session.execute(
            select(InstitutionSetting).where(InstitutionSetting.institution_id == inst.id)
        )).scalars().all()
    }
    assert settings["tenant_archetype"] == "k12_school"
    assert settings["receipt_number_prefix"] == "RCPT"

    series = (await db_session.execute(select(DocumentSeries))).scalars().all()
    by_key = {row.series_key: row.next_value for row in series}
    assert by_key["application"] == 1
    assert by_key["fee_receipt"] == 451
    # Application/admission numbers are per fiscal year; receipts are not.
    fiscal_rows = {row.series_key: row.fiscal_key for row in series}
    assert fiscal_rows["application"] == fiscal_rows["admission"] != ""
    assert fiscal_rows["fee_receipt"] == fiscal_rows["certificate"] == ""
    assert settings["admission_number_prefix"] == "ADM"
    assert settings["receipt_number_prefix"] == "RCPT"


@pytest.mark.asyncio
async def test_publish_refuses_open_gates_without_writing(db_session):
    inst = await _tenant(db_session, "publish-bad")
    with pytest.raises(GatesNotClearedError) as exc:
        await publish_onboarding(
            db_session, institution_id=inst.id, gates=_gates(bad_pan=True),
            archetype="k12_school", state="Telangana", today=TODAY,
            reason="bad publish", actor_id="operator", actor_email=None,
        )
    assert exc.value.issues
    rows = (await db_session.execute(
        select(TenantOnboardingRecord).where(
            TenantOnboardingRecord.institution_id == inst.id
        )
    )).scalars().all()
    assert rows == []
