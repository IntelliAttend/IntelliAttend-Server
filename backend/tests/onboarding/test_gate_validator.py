"""Adversarial Gate 1 (Legal & Statutory) validator tests."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.services.onboarding.canonical_hash import (
    canonical_onboarding_json,
    canonical_onboarding_payload,
    compute_onboarding_payload_sha256,
)
from app.services.onboarding.constants import ONBOARDING_SERIES_KEYS
from app.services.onboarding.gate_validator import (
    AssetDigestRef,
    BreachEscalationPayload,
    ChannelAttestationPayload,
    CommsGatePayload,
    ComplianceGatePayload,
    ConsentNoticePayload,
    DomainConfigPayload,
    FeeFirmPayload,
    FinancialGatePayload,
    GovernanceGatePayload,
    GateValidationResult,
    GovtCodesPayload,
    GrievanceOfficerPayload,
    LegalGatePayload,
    OnboardingAssetsPayload,
    OnboardingGatesPayload,
    OwnerContactPayload,
    PendingExceptionPayload,
    RawSecretRejectedError,
    RetentionPolicyPayload,
    SignatoryPayload,
    SmsDltConfigPayload,
    StartingCounterPayload,
    VaultSecretRef,
    WabaConfigPayload,
    assert_no_raw_secret,
    counter_projection,
    financial_gstin_coverage,
    validate_all_gates,
    resolved_breach_escalation,
    validate_comms_gate,
    validate_compliance_gate,
    validate_financial_gate,
    validate_governance_gate,
    validate_legal_gate,
)

TODAY = date(2026, 1, 1)
FUTURE = date(2027, 1, 1)
VALID_SHA = "a" * 64
VALID_GSTIN = "27AAPFU0939F1ZV"


def _asset(name: str) -> AssetDigestRef:
    return AssetDigestRef(storage_key=f"onboarding/{name}.png", sha256=VALID_SHA)


def _payload(
    archetype: str,
    *,
    govt_codes: GovtCodesPayload | None = None,
    gstin: str | None = None,
    registration_authority: str | None = None,
    pan: str = "ABCDE1234F",
    designation: str = "Principal",
    custom_designation: str | None = None,
    pending_exceptions: tuple[PendingExceptionPayload, ...] = (),
    gst_exempt_below_threshold: bool = False,
    gstin_covered_by_firms: bool = False,
) -> LegalGatePayload:
    if govt_codes is None:
        govt_codes = GovtCodesPayload()
    return LegalGatePayload(
        entity_type="trust",
        legal_name="Test Education Trust",
        registration_no="REG-123",
        registration_authority=registration_authority,
        pan=pan,
        gstin=gstin,
        gst_exempt_below_threshold=gst_exempt_below_threshold,
        gstin_covered_by_firms=gstin_covered_by_firms,
        govt_codes=govt_codes,
        signatory=SignatoryPayload(
            name="Test Signatory",
            designation=designation,
            custom_designation=custom_designation,
            signature_asset=_asset("signature"),
        ),
        assets=OnboardingAssetsPayload(
            logo=_asset("logo"), letterhead=_asset("letterhead"), seal=_asset("seal")
        ),
        pending_exceptions=pending_exceptions,
    )


def _k12_codes(**overrides) -> GovtCodesPayload:
    values = dict(
        udise_plus="UDISE123",
        board_name="CBSE",
        board_affiliation_no="AFF-1",
        school_code="SCH-1",
        state_recognition_no="REC-1",
    )
    values.update(overrides)
    return GovtCodesPayload(**values)


def _engineering_codes(**overrides) -> GovtCodesPayload:
    values = dict(
        aishe_code="A-1234",
        regulatory_body="aicte",
        regulatory_approval_id="AICTE-1",
        affiliating_university_code="JNTUH",
    )
    values.update(overrides)
    return GovtCodesPayload(**values)


def _university_codes(**overrides) -> GovtCodesPayload:
    values = dict(
        aishe_code="A-5678",
        regulatory_body="ugc",
        regulatory_approval_id="UGC-1",
        affiliating_university_code="OSMANIA",
    )
    values.update(overrides)
    return GovtCodesPayload(**values)


def _coaching_codes(**overrides) -> GovtCodesPayload:
    values = dict(not_applicable=("udise_plus", "aishe_code", "aicte"))
    values.update(overrides)
    return GovtCodesPayload(**values)


def _codes(result: GateValidationResult) -> set[str]:
    return {issue.code for issue in result.issues}


# ── valid archetype matrix ──────────────────────────────────────────────────
@pytest.mark.parametrize("archetype,codes,gstin,authority", [
    ("k12_school", _k12_codes(), None, None),
    ("engineering_college", _engineering_codes(), VALID_GSTIN, None),
    ("university", _university_codes(), VALID_GSTIN, None),
    ("coaching_center", _coaching_codes(), VALID_GSTIN, "company"),
    ("coaching_center", _coaching_codes(), None, "llp"),
])
def test_legal_gate_valid_archetype_matrix(archetype, codes, gstin, authority):
    result = validate_legal_gate(
        _payload(archetype, govt_codes=codes, gstin=gstin, registration_authority=authority,
                 gst_exempt_below_threshold=gstin is None and archetype == "coaching_center"),
        archetype=archetype, has_taxable_heads=gstin is not None, today=TODAY,
    )
    assert result.valid, result.issues
    assert result.issues == ()
    assert result.has_pending_exceptions is False


def test_legal_gate_coaching_gst_exempt_attestation():
    result = validate_legal_gate(
        _payload("coaching_center", govt_codes=_coaching_codes(),
                 registration_authority="udyam", gst_exempt_below_threshold=True),
        archetype="coaching_center", has_taxable_heads=True, today=TODAY,
    )
    assert result.valid, result.issues


# ── missing statutory fields ────────────────────────────────────────────────
@pytest.mark.parametrize("archetype,codes,expected", [
    ("k12_school", _k12_codes(udise_plus=None), "STATUTORY_CODE_REQUIRED"),
    ("k12_school", _k12_codes(board_affiliation_no=None), "STATUTORY_CODE_REQUIRED"),
    ("engineering_college", _engineering_codes(aishe_code=None), "STATUTORY_CODE_REQUIRED"),
    ("engineering_college", _engineering_codes(regulatory_approval_id=None), "STATUTORY_CODE_REQUIRED"),
    ("engineering_college", _engineering_codes(affiliating_university_code=None), "AFFILIATION_REQUIRED"),
    ("university", _university_codes(aishe_code=None), "STATUTORY_CODE_REQUIRED"),
])
def test_legal_gate_missing_statutory_fields_fail(archetype, codes, expected):
    result = validate_legal_gate(
        _payload(archetype, govt_codes=codes), archetype=archetype, today=TODAY
    )
    assert not result.valid
    assert expected in _codes(result)


def test_legal_gate_aicte_rejected_for_general_degree():
    result = validate_legal_gate(
        _payload("university", govt_codes=_university_codes(regulatory_body="aicte")),
        archetype="university", today=TODAY,
    )
    assert not result.valid
    assert "REGULATORY_BODY_INVALID" in _codes(result)


# ── invalid identity / assets ───────────────────────────────────────────────
def test_legal_gate_invalid_pan_fails():
    result = validate_legal_gate(
        _payload("k12_school", govt_codes=_k12_codes(), pan="abcde1234f"),
        archetype="k12_school", today=TODAY,
    )
    assert "PAN_INVALID" in _codes(result)


def test_legal_gate_invalid_gstin_fails():
    result = validate_legal_gate(
        _payload("engineering_college", govt_codes=_engineering_codes(), gstin="bad"),
        archetype="engineering_college", today=TODAY,
    )
    assert "GSTIN_INVALID" in _codes(result)


def test_legal_gate_gstin_required_when_taxable():
    result = validate_legal_gate(
        _payload("engineering_college", govt_codes=_engineering_codes()),
        archetype="engineering_college", has_taxable_heads=True, today=TODAY,
    )
    assert "GSTIN_REQUIRED" in _codes(result)


def test_legal_gate_gstin_covered_by_firms_is_explicit():
    result = validate_legal_gate(
        _payload("engineering_college", govt_codes=_engineering_codes(),
                 gstin_covered_by_firms=True),
        archetype="engineering_college", has_taxable_heads=True, today=TODAY,
    )
    assert result.valid, result.issues


def test_legal_gate_short_asset_sha_fails():
    payload = _payload("k12_school", govt_codes=_k12_codes())
    bad = payload.assets.logo.model_copy(update={"sha256": "short"})
    payload = payload.model_copy(update={"assets": payload.assets.model_copy(update={"logo": bad})})
    result = validate_legal_gate(payload, archetype="k12_school", today=TODAY)
    assert "ASSET_SHA256_INVALID" in _codes(result)


def test_legal_gate_unknown_designation_without_custom_flag_fails():
    result = validate_legal_gate(
        _payload("k12_school", govt_codes=_k12_codes(), designation="Wizard"),
        archetype="k12_school", today=TODAY,
    )
    assert "SIGNATORY_DESIGNATION_INVALID" in _codes(result)


def test_legal_gate_unknown_designation_with_custom_flag_passes():
    result = validate_legal_gate(
        _payload("k12_school", govt_codes=_k12_codes(), designation="Wizard",
                 custom_designation="Wizard"),
        archetype="k12_school", today=TODAY,
    )
    assert result.valid, result.issues


def test_legal_gate_forbids_aadhaar_extra_field():
    with pytest.raises(ValidationError):
        GovtCodesPayload(aadhaar_number="123456789012")
    raw = _payload("k12_school", govt_codes=_k12_codes()).model_dump()
    raw["aadhaar_number"] = "123456789012"
    with pytest.raises(ValidationError):
        LegalGatePayload.model_validate(raw)


# ── pending statutory exceptions ────────────────────────────────────────────
def _pending(field_name: str, **overrides) -> PendingExceptionPayload:
    values = dict(
        field=field_name,
        expected_by=FUTURE,
        evidence_ref="ticket-123",
        approved_by="platform-admin",
        approved_at=datetime(2025, 12, 1, tzinfo=timezone.utc),
    )
    values.update(overrides)
    return PendingExceptionPayload(**values)


def test_legal_gate_approved_pending_udise_passes_with_signal():
    result = validate_legal_gate(
        _payload("k12_school", govt_codes=_k12_codes(udise_plus=None),
                 pending_exceptions=(_pending("udise_plus"),)),
        archetype="k12_school", today=TODAY,
    )
    assert result.valid, result.issues
    assert result.has_pending_exceptions is True


def test_legal_gate_approved_pending_aishe_passes_with_signal():
    result = validate_legal_gate(
        _payload("engineering_college", govt_codes=_engineering_codes(aishe_code=None),
                 pending_exceptions=(_pending("aishe_code"),)),
        archetype="engineering_college", today=TODAY,
    )
    assert result.valid, result.issues
    assert result.has_pending_exceptions is True


@pytest.mark.parametrize("exception", [
    _pending("udise_plus", expected_by=date(2025, 1, 1)),
    _pending("udise_plus", evidence_ref=" "),
    _pending("udise_plus", approved_by=" "),
    _pending("pan"),
    _pending("legal_name"),
])
def test_legal_gate_bad_pending_exceptions_fail(exception):
    result = validate_legal_gate(
        _payload("k12_school", govt_codes=_k12_codes(udise_plus=None),
                 pending_exceptions=(exception,)),
        archetype="k12_school", today=TODAY,
    )
    assert not result.valid
    assert result.has_pending_exceptions is False


# ── Gate 2: DPDP & Compliance ───────────────────────────────────────────────
def _asset_ref(name: str = "contract", sha: str = VALID_SHA) -> dict:
    return {"storage_key": f"onboarding/{name}.pdf", "sha256": sha}


def _notice(version: str = "v1", body: str = "Consent notice body") -> dict:
    return {"version": version, "body_text": body}


def _compliance(**overrides) -> ComplianceGatePayload:
    raw = {
        "msa_ref": _asset_ref("msa"),
        "order_form_ref": _asset_ref("order"),
        "dpa_ref": _asset_ref("dpa"),
        "dpa_accepted": True,
        "dpa_signatory": "Chairman",
        "dpa_accepted_at": datetime(2025, 12, 1, tzinfo=timezone.utc),
        "grievance_officer": {
            "name": "Grievance Officer", "email": "grievance@example.com",
            "phone": "9876543210", "address": "Campus address", "sla_days": 90,
        },
        "notices_by_lang": {"en": _notice(), "te": _notice("v1-te")},
        "retention": {
            "processing_logs": 1, "financial_tax": 8,
            "contracts": 8, "academic_tc": "permanent",
        },
    }
    raw.update(overrides)
    return ComplianceGatePayload.model_validate(raw)


def test_compliance_valid_telangana_payload():
    result = validate_compliance_gate(_compliance(), state="Telangana")
    assert result.valid, result.issues
    assert result.issues == ()
    assert result.has_pending_exceptions is False
    fallback = resolved_breach_escalation(_compliance())
    assert fallback.email == "grievance@example.com"


def test_compliance_missing_primary_state_language_fails():
    result = validate_compliance_gate(
        _compliance(notices_by_lang={"en": _notice()}), state="Telangana"
    )
    assert not result.valid
    assert "NOTICE_LANG_REQUIRED" in _codes(result)


def test_compliance_en_only_state_passes():
    result = validate_compliance_gate(
        _compliance(notices_by_lang={"en": _notice()}), state="Nagaland"
    )
    assert result.valid, result.issues


@pytest.mark.parametrize("state", ["Atlantis", ""])
def test_compliance_unknown_state_fails(state: str):
    result = validate_compliance_gate(_compliance(), state=state)
    assert "STATE_UNKNOWN" in _codes(result)


def test_compliance_unknown_language_code_fails():
    notices = {"en": _notice(), "te": _notice(), "xx": _notice()}
    result = validate_compliance_gate(_compliance(notices_by_lang=notices), state="Telangana")
    assert "NOTICE_LANG_UNSUPPORTED" in _codes(result)


@pytest.mark.parametrize("sla", [0, 91])
def test_compliance_grievance_sla_bounds_fail(sla: int):
    officer = {
        "name": "Grievance Officer", "email": "grievance@example.com",
        "phone": "9876543210", "address": "Campus address", "sla_days": sla,
    }
    result = validate_compliance_gate(_compliance(grievance_officer=officer), state="Telangana")
    assert "GRIEVANCE_SLA_INVALID" in _codes(result)


@pytest.mark.parametrize("field", ["address", "phone", "email"])
def test_compliance_grievance_required_fields_fail(field: str):
    officer = {
        "name": "Grievance Officer", "email": "grievance@example.com",
        "phone": "9876543210", "address": "Campus address", "sla_days": 90,
    }
    officer[field] = ""
    result = validate_compliance_gate(_compliance(grievance_officer=officer), state="Telangana")
    assert not result.valid


def test_compliance_explicit_breach_contact_is_validated():
    result = validate_compliance_gate(
        _compliance(breach_escalation={"name": "B", "email": "bad", "phone": "x"}),
        state="Telangana",
    )
    assert "CONTACT_EMAIL_INVALID" in _codes(result)
    assert "CONTACT_PHONE_INVALID" in _codes(result)


def test_compliance_dpa_acceptance_required():
    result = validate_compliance_gate(_compliance(dpa_accepted=False), state="Telangana")
    assert "DPA_NOT_ACCEPTED" in _codes(result)


def test_compliance_naive_dpa_timestamp_fails():
    result = validate_compliance_gate(
        _compliance(dpa_accepted_at=datetime(2025, 12, 1)), state="Telangana"
    )
    assert "DPA_ACCEPTED_AT_NAIVE" in _codes(result)


@pytest.mark.parametrize("field", ["msa_ref", "order_form_ref", "dpa_ref"])
def test_compliance_missing_signed_asset_fails(field: str):
    result = validate_compliance_gate(_compliance(**{field: None}), state="Telangana")
    assert "ASSET_REQUIRED" in _codes(result)


def test_compliance_bad_asset_sha_fails():
    result = validate_compliance_gate(
        _compliance(dpa_ref=_asset_ref("dpa", "short")), state="Telangana"
    )
    assert "ASSET_SHA256_INVALID" in _codes(result)


@pytest.mark.parametrize("field,value", [
    ("processing_logs", 4), ("processing_logs", 7),
    ("financial_tax", 4), ("contracts", 7),
])
def test_compliance_retention_bucket_violations_fail(field: str, value: int):
    retention = {
        "processing_logs": 1, "financial_tax": 8,
        "contracts": 8, "academic_tc": "permanent",
    }
    retention[field] = value
    result = validate_compliance_gate(_compliance(retention=retention), state="Telangana")
    assert "RETENTION_BUCKET_INVALID" in _codes(result)


@pytest.mark.parametrize("field,value", [
    ("processing_logs", 0),
    ("financial_tax", 5),
    ("contracts", 6),
    ("academic_tc", 10),
])
def test_compliance_retention_floor_violations_fail(field: str, value: int | str):
    retention = {
        "processing_logs": 1, "financial_tax": 8,
        "contracts": 8, "academic_tc": "permanent",
    }
    retention[field] = value
    result = validate_compliance_gate(_compliance(retention=retention), state="Telangana")
    assert _codes(result) & {"RETENTION_FLOOR_VIOLATION", "RETENTION_BUCKET_INVALID"}


def test_compliance_permanent_retention_passes_all_floors():
    result = validate_compliance_gate(
        _compliance(retention={
            "processing_logs": "permanent", "financial_tax": "permanent",
            "contracts": "permanent", "academic_tc": "permanent",
        }), state="Telangana",
    )
    assert result.valid, result.issues


@pytest.mark.parametrize("extra", ["breach_contact_72h", "aadhaar_number"])
def test_compliance_forbidden_extra_keys_rejected(extra: str):
    raw = _compliance().model_dump()
    raw[extra] = "x"
    with pytest.raises(ValidationError):
        ComplianceGatePayload.model_validate(raw)


# ── Gate 3: Financial firms, GSTIN and counters ────────────────────────────
_PREFIXES = {
    "application": "APP", "admission": "ADM",
    "fee_receipt": "RCPT", "certificate": "CERT",
}


def _counters(**overrides) -> tuple[dict, ...]:
    rows = []
    for key in ONBOARDING_SERIES_KEYS:
        rows.append({"series_key": key, "last_used": 0 if key == "application" else 450,
                     "prefix": _PREFIXES[key]})
    if overrides:
        index = overrides.pop("index", 0)
        rows[index].update(overrides)
    return tuple(rows)


def _financial(**overrides) -> FinancialGatePayload:
    raw = {
        "firms": [
            {"code": "TUITION", "name": "Tuition Trust", "taxable": False},
            {"code": "TRANSPORT", "name": "Transport Firm", "taxable": True,
             "gstin": VALID_GSTIN,
             "gateway_ref": {"provider": "env_local", "ref": "env://RAZORPAY_KEY_REF",
                             "public_meta": {"mode": "live"}}},
        ],
        "default_gstin": VALID_GSTIN,
        "counters": _counters(),
        "policies": {
            "fiscal_year_start_month": 4, "late_fee_rule": "10% after due date",
            "concession_ceiling": Decimal("50000"), "refund_policy": "No refund after term start",
        },
    }
    raw.update(overrides)
    return FinancialGatePayload.model_validate(raw)


def test_financial_valid_payload_and_next_values():
    payload = _financial()
    result = validate_financial_gate(payload)
    assert result.valid, result.issues
    projection = counter_projection(payload)
    assert projection["application"] == ("APP", 1)
    assert projection["fee_receipt"] == ("RCPT", 451)
    assert financial_gstin_coverage(payload) is True


def test_financial_missing_exempt_firm_fails():
    payload = _financial(firms=[{
        "code": "TRANSPORT", "name": "Transport", "taxable": True, "gstin": VALID_GSTIN,
    }])
    assert "EXEMPT_FIRM_REQUIRED" in _codes(validate_financial_gate(payload))


def test_financial_duplicate_firm_codes_fail():
    payload = _financial(firms=[
        {"code": "TUITION", "name": "Tuition", "taxable": False},
        {"code": "tuition", "name": "Other", "taxable": False},
    ])
    assert "FIRM_CODE_DUPLICATE" in _codes(validate_financial_gate(payload))


def test_financial_taxable_firm_without_gstin_fails():
    payload = _financial(firms=[
        {"code": "TUITION", "name": "Tuition", "taxable": False},
        {"code": "TRANSPORT", "name": "Transport", "taxable": True},
    ])
    assert "FIRM_GSTIN_REQUIRED" in _codes(validate_financial_gate(payload))
    assert financial_gstin_coverage(payload) is False


@pytest.mark.parametrize("field", ["firms", "default_gstin"])
def test_financial_invalid_gstin_fails(field: str):
    if field == "firms":
        payload = _financial(firms=[
            {"code": "TUITION", "name": "Tuition", "taxable": False},
            {"code": "TRANSPORT", "name": "Transport", "taxable": True, "gstin": "bad"},
        ])
    else:
        payload = _financial(default_gstin="bad")
    assert "GSTIN_INVALID" in _codes(validate_financial_gate(payload))


@pytest.mark.parametrize("counters,expected", [
    (_counters()[:-1], "COUNTER_SERIES_MISSING"),
    (_counters(index=0, series_key="admission"), "COUNTER_SERIES_DUPLICATE"),
    (_counters(index=0, series_key="unknown"), "COUNTER_SERIES_UNKNOWN"),
    (_counters(index=0, last_used=-1), "COUNTER_LAST_USED_INVALID"),
    (_counters(index=0, prefix=""), "COUNTER_PREFIX_INVALID"),
    (_counters(index=0, prefix="A" * 21), "COUNTER_PREFIX_INVALID"),
    (_counters(index=0, prefix="ab c"), "COUNTER_PREFIX_INVALID"),
])
def test_financial_bad_counters_fail(counters, expected):
    result = validate_financial_gate(_financial(counters=counters))
    assert expected in _codes(result)


@pytest.mark.parametrize("policies,expected", [
    ({"fiscal_year_start_month": 0}, "POLICY_MONTH_INVALID"),
    ({"fiscal_year_start_month": 13}, "POLICY_MONTH_INVALID"),
    ({"concession_ceiling": Decimal("-1")}, "POLICY_CONCESSION_INVALID"),
    ({"late_fee_rule": ""}, "POLICY_LATE_FEE_REQUIRED"),
    ({"refund_policy": ""}, "POLICY_REFUND_REQUIRED"),
])
def test_financial_bad_policies_fail(policies, expected):
    base = {
        "fiscal_year_start_month": 4, "late_fee_rule": "rule",
        "concession_ceiling": Decimal("100"), "refund_policy": "policy",
    }
    base.update(policies)
    result = validate_financial_gate(_financial(policies=base))
    assert expected in _codes(result)


@pytest.mark.parametrize("non_finite", [Decimal("NaN"), Decimal("Infinity")])
def test_financial_non_finite_concession_rejected_at_model(non_finite: Decimal):
    with pytest.raises(ValidationError):
        _financial(policies={
            "fiscal_year_start_month": 4, "late_fee_rule": "rule",
            "concession_ceiling": non_finite, "refund_policy": "policy",
        })


@pytest.mark.parametrize("secret", [
    {"provider": "env_local", "ref": "rzp_live_abc123"},
    {"provider": "env_local", "ref": "sk_live_abc123"},
    {"provider": "vault", "ref": "eyJhbGciOi.eyJzdWIi.abc"},
    {"provider": "vault", "ref": "vault://secret/data/k", "public_meta": {"key": "sk_live_abc"}},
])
def test_financial_raw_secret_in_ref_or_meta_fails(secret: dict):
    firms = [
        {"code": "TUITION", "name": "Tuition", "taxable": False},
        {"code": "TRANSPORT", "name": "Transport", "taxable": True,
         "gstin": VALID_GSTIN, "gateway_ref": secret},
    ]
    result = validate_financial_gate(_financial(firms=firms))
    assert "RAW_SECRET_DETECTED" in _codes(result) or "VAULT_REF_INVALID" in _codes(result)


@pytest.mark.parametrize("extra", ["breach_contact_72h", "aadhaar_number", "netbanking_password"])
def test_financial_forbidden_extra_keys_rejected(extra: str):
    raw = _financial().model_dump()
    raw[extra] = "x"
    with pytest.raises(ValidationError):
        FinancialGatePayload.model_validate(raw)


def test_financial_vault_ref_model_is_strict():
    ref = VaultSecretRef(provider="env_local", ref="env://KEY")
    assert ref.provider == "env_local"
    assert StartingCounterPayload(series_key="application", last_used=0, prefix="APP").computed_next_value == 1


# ── Gate 4: Domain, TRAI DLT, secret guards ─────────────────────────────────
_AWARE = datetime(2025, 12, 1, tzinfo=timezone.utc)
_VAULT = {"provider": "env_local", "ref": "env://SMTP_PASSWORD_REF"}


def _attestation(**overrides) -> dict:
    raw = {"status": "verified", "verification_mode": "operator_attested",
           "verified_by": "operator", "verified_at": _AWARE, "evidence_ref": "ticket-1"}
    raw.update(overrides)
    return raw


def _comms(**overrides) -> CommsGatePayload:
    raw = {
        "domain": {
            "mode": "custom_domain", "host": "erp.college.edu.in",
            "dns_attested": True, "tls_attested": True, "evidence_ref": "dns-tls-1",
            "attestation": _attestation(),
        },
        "email_mode": "custom_smtp", "smtp_ref": dict(_VAULT),
        "spf_dkim_attested": True,
        "sms": {
            "enabled": True, "dlt_entity_id": "ENT123", "dlt_sender_header": "ABCDEF",
            "dlt_template_ids": ("TMPL1", "TMPL2"), "dlt_pe_tm_chain_id": "CHAIN1",
            "dlt_pe_tm_chain_approved": True, "attestation": _attestation(),
        },
        "waba": {"enabled": True, "ref": dict(_VAULT)},
    }
    raw.update(overrides)
    return CommsGatePayload.model_validate(raw)


def test_comms_valid_full_channel_matrix():
    result = validate_comms_gate(_comms())
    assert result.valid, result.issues
    assert result.issues == ()


def test_comms_valid_minimal_channel_matrix():
    payload = _comms(domain={
        "mode": "platform_subdomain", "host": None,
    }, email_mode="platform_default", smtp_ref=None, spf_dkim_attested=False,
        sms={
            "enabled": False, "sms_disabled_attested": True,
        }, waba={"enabled": False})
    result = validate_comms_gate(payload)
    assert result.valid, result.issues


@pytest.mark.parametrize("domain,expected", [
    ({"mode": "custom_domain", "host": "https://erp.college.edu", "dns_attested": True,
      "tls_attested": True, "evidence_ref": "x"}, "DOMAIN_HOST_INVALID"),
    ({"mode": "custom_domain", "host": "erp.college.edu", "dns_attested": False,
      "tls_attested": True, "evidence_ref": "x"}, "DOMAIN_DNS_UNATTESTED"),
    ({"mode": "custom_domain", "host": "erp.college.edu", "dns_attested": True,
      "tls_attested": False, "evidence_ref": "x"}, "DOMAIN_TLS_UNATTESTED"),
    ({"mode": "custom_domain", "host": "erp.college.edu", "dns_attested": True,
      "tls_attested": True, "evidence_ref": ""}, "DOMAIN_EVIDENCE_REQUIRED"),
])
def test_comms_bad_custom_domain_fails(domain, expected):
    assert expected in _codes(validate_comms_gate(_comms(domain=domain)))


@pytest.mark.parametrize("sms,expected", [
    ({"enabled": True, "dlt_entity_id": "ENT1", "dlt_sender_header": "ABCDEF",
      "dlt_template_ids": ("T1",), "dlt_pe_tm_chain_id": "CHAIN1",
      "dlt_pe_tm_chain_approved": False}, "DLT_PE_TM_CHAIN_NOT_APPROVED"),
    ({"enabled": True, "dlt_entity_id": "ENT1", "dlt_sender_header": "ABCDEF",
      "dlt_template_ids": ("T1",), "dlt_pe_tm_chain_id": "",
      "dlt_pe_tm_chain_approved": True}, "DLT_PE_TM_CHAIN_REQUIRED"),
    ({"enabled": True, "dlt_entity_id": "ENT1", "dlt_sender_header": "ABCDE",
      "dlt_template_ids": ("T1",), "dlt_pe_tm_chain_id": "CHAIN1",
      "dlt_pe_tm_chain_approved": True}, "DLT_SENDER_HEADER_INVALID"),
    ({"enabled": True, "dlt_entity_id": "ENT1", "dlt_sender_header": "ABCDEF",
      "dlt_template_ids": (), "dlt_pe_tm_chain_id": "CHAIN1",
      "dlt_pe_tm_chain_approved": True}, "DLT_TEMPLATES_REQUIRED"),
    ({"enabled": False, "sms_disabled_attested": False}, "SMS_DISABLED_UNATTESTED"),
])
def test_comms_bad_sms_configuration_fails(sms, expected):
    assert expected in _codes(validate_comms_gate(_comms(sms=sms)))


def test_comms_custom_smtp_requires_ref_and_spf_dkim():
    assert "VAULT_REF_REQUIRED" in _codes(
        validate_comms_gate(_comms(smtp_ref=None))
    )
    assert "SPF_DKIM_UNATTESTED" in _codes(
        validate_comms_gate(_comms(spf_dkim_attested=False))
    )


def test_comms_waba_enabled_requires_ref():
    assert "VAULT_REF_REQUIRED" in _codes(
        validate_comms_gate(_comms(waba={"enabled": True}))
    )


def test_comms_naive_attestation_timestamp_fails():
    domain = {
        "mode": "custom_domain", "host": "erp.college.edu.in",
        "dns_attested": True, "tls_attested": True, "evidence_ref": "x",
        "attestation": _attestation(verified_at=datetime(2025, 12, 1)),
    }
    assert "ATTESTATION_VERIFIED_AT_NAIVE" in _codes(
        validate_comms_gate(_comms(domain=domain))
    )


@pytest.mark.parametrize("secret", [
    "rzp_live_abc123", "rzp_test_abc123", "sk_live_abc123", "sk_test_abc123",
    "pk_live_abc123", "EAAGabcdef", "AIzaSyABC123", "ghp_abcdef", "xoxb-123-456",
    "eyJhbGciOi.eyJzdWIi.abc", "SuperSecretPlaintextPassword123!",
])
def test_comms_raw_secret_guard_never_echoes_value(secret: str):
    with pytest.raises(RawSecretRejectedError) as exc:
        assert_no_raw_secret(secret)
    assert "RAW_SECRET_REJECTED" in str(exc.value)
    assert secret not in str(exc.value)


@pytest.mark.parametrize("field", ["smtp_ref", "waba"])
def test_comms_raw_secret_in_model_produces_generic_issue(field: str):
    raw_secret = "rzp_live_abc123xyz"
    payload = _comms(**{field: {"provider": "env_local", "ref": raw_secret}}
                     if field == "smtp_ref" else
                     {"waba": {"enabled": True, "ref": {"provider": "env_local", "ref": raw_secret}}})
    result = validate_comms_gate(payload)
    assert not result.valid
    assert all(raw_secret not in issue.message for issue in result.issues)


def test_comms_raw_secret_in_public_meta_never_echoed():
    secret = "sk_live_abcdef"
    result = validate_comms_gate(
        _comms(smtp_ref={"provider": "env_local", "ref": "env://KEY",
                         "public_meta": {"hint": secret}})
    )
    assert not result.valid
    assert all(secret not in issue.message for issue in result.issues)


@pytest.mark.parametrize("extra", ["breach_contact_72h", "aadhaar_number", "smtp_password"])
def test_comms_forbidden_extra_keys_rejected(extra: str):
    raw = _comms().model_dump()
    raw[extra] = "x"
    with pytest.raises(ValidationError):
        CommsGatePayload.model_validate(raw)


# ── Gate 5: Governance and composite validation ────────────────────────────
def _governance(**overrides) -> GovernanceGatePayload:
    raw = {
        "academic_owner": {"name": "Academic Owner", "email": "academic@school.edu"},
        "accounts_owner": {"name": "Accounts Owner", "email": "accounts@school.edu"},
        "single_owner_attested": False,
        "attested_by": "platform-admin",
        "attested_at": _AWARE,
    }
    raw.update(overrides)
    return GovernanceGatePayload.model_validate(raw)


def _gates(archetype: str, legal: LegalGatePayload | None = None) -> OnboardingGatesPayload:
    if legal is None:
        if archetype == "k12_school":
            legal = _payload(archetype, govt_codes=_k12_codes())
        elif archetype == "engineering_college":
            legal = _payload(archetype, govt_codes=_engineering_codes())
        elif archetype == "university":
            legal = _payload(archetype, govt_codes=_university_codes())
        else:
            legal = _payload(archetype, govt_codes=_coaching_codes(),
                             registration_authority="company")
    return OnboardingGatesPayload(
        legal=legal, compliance=_compliance(), financial=_financial(),
        comms=_comms(), governance=_governance(),
    )


def test_governance_distinct_owners_pass():
    result = validate_governance_gate(_governance())
    assert result.valid, result.issues


def test_governance_same_email_with_case_and_whitespace_fails():
    payload = _governance(accounts_owner={
        "name": "Accounts Owner", "email": "  ACADEMIC@SCHOOL.EDU  ",
    })
    assert "OWNERS_NOT_DISTINCT" in _codes(validate_governance_gate(payload))


def test_governance_same_email_with_attestation_passes():
    payload = _governance(
        accounts_owner={"name": "Same Person", "email": "Dir@School.EDU"},
        academic_owner={"name": "Same Person", "email": " dir@school.edu "},
        single_owner_attested=True,
    )
    assert validate_governance_gate(payload).valid


def test_governance_naive_attested_at_fails():
    payload = _governance(attested_at=datetime(2025, 12, 1))
    assert "ATTESTED_AT_NAIVE" in _codes(validate_governance_gate(payload))


def test_governance_blank_attested_by_and_bad_email_fail():
    payload = _governance(attested_by=" ", academic_owner={"name": "A", "email": "bad"})
    codes = _codes(validate_governance_gate(payload))
    assert "ATTESTED_BY_REQUIRED" in codes
    assert "OWNER_EMAIL_INVALID" in codes


@pytest.mark.parametrize("extra", ["breach_contact_72h", "aadhaar_number", "primary_owner"])
def test_governance_forbidden_extra_keys_rejected(extra: str):
    raw = _governance().model_dump()
    raw[extra] = "x"
    with pytest.raises(ValidationError):
        GovernanceGatePayload.model_validate(raw)


@pytest.mark.parametrize("archetype", [
    "k12_school", "engineering_college", "university", "coaching_center",
])
def test_all_gates_happy_path_across_archetypes(archetype: str):
    result = validate_all_gates(
        _gates(archetype), archetype=archetype, state="Telangana", today=TODAY
    )
    assert result.valid, result.issues


def test_all_gates_cross_gate_gstin_coverage_satisfies_gate_one():
    # No institution-level GSTIN; the taxable transport firm carries one.
    result = validate_all_gates(
        _gates("engineering_college"), archetype="engineering_college",
        state="Telangana", today=TODAY,
    )
    assert result.valid, result.issues
    assert "GSTIN_REQUIRED" not in _codes(result)


def test_all_gates_taxable_firm_without_gstin_fails_cleanly():
    financial = _financial(firms=[
        {"code": "TUITION", "name": "Tuition", "taxable": False},
        {"code": "TRANSPORT", "name": "Transport", "taxable": True},
    ])
    payload = _gates("engineering_college").model_copy(update={"financial": financial})
    result = validate_all_gates(
        payload, archetype="engineering_college", state="Telangana", today=TODAY
    )
    assert not result.valid
    assert {"GSTIN_REQUIRED", "FIRM_GSTIN_REQUIRED"} <= _codes(result)


def test_all_gates_aggregates_multi_gate_failures_in_order():
    legal = _payload("k12_school", govt_codes=_k12_codes(), pan="bad")
    comms = _comms(sms={
        "enabled": True, "dlt_entity_id": "ENT1", "dlt_sender_header": "ABCDEF",
        "dlt_template_ids": ("T1",), "dlt_pe_tm_chain_id": "CHAIN1",
        "dlt_pe_tm_chain_approved": False,
    })
    payload = _gates("k12_school", legal=legal).model_copy(update={"comms": comms})
    result = validate_all_gates(
        payload, archetype="k12_school", state="Telangana", today=TODAY
    )
    gates = [issue.gate for issue in result.issues]
    assert gates == sorted(gates, key=lambda g: ["legal", "compliance", "financial", "comms", "governance"].index(g))
    assert "PAN_INVALID" in _codes(result)
    assert "DLT_PE_TM_CHAIN_NOT_APPROVED" in _codes(result)


def test_all_gates_pending_exception_propagates():
    legal = _payload("k12_school", govt_codes=_k12_codes(udise_plus=None),
                     pending_exceptions=(_pending("udise_plus"),))
    result = validate_all_gates(
        _gates("k12_school", legal=legal), archetype="k12_school",
        state="Telangana", today=TODAY,
    )
    assert result.valid, result.issues
    assert result.has_pending_exceptions is True


@pytest.mark.parametrize("mode", ["update", "subscription"])
def test_all_gates_mode_requires_prior_locked_sha(mode: str):
    payload = _gates("k12_school")
    without = validate_all_gates(
        payload, archetype="k12_school", state="Telangana", today=TODAY, mode=mode
    )
    assert "PRIOR_LOCKED_SHA256_REQUIRED" in _codes(without)
    with_hash = validate_all_gates(
        payload, archetype="k12_school", state="Telangana", today=TODAY,
        mode=mode, prior_locked_sha256="a" * 64,
    )
    assert with_hash.valid, with_hash.issues


# ── Canonical hashing (Decision 51) ────────────────────────────────────────
def _mutate(base: OnboardingGatesPayload, path: tuple, value) -> OnboardingGatesPayload:
    raw = base.model_dump()
    node = raw
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return OnboardingGatesPayload.model_validate(raw)


def _hash(payload: OnboardingGatesPayload) -> str:
    return compute_onboarding_payload_sha256(payload)


def _hash_base() -> OnboardingGatesPayload:
    legal = _payload(
        "k12_school", govt_codes=_k12_codes(),
        pending_exceptions=(_pending(
            "udise_plus", approved_at=datetime.fromisoformat("2026-12-06T17:30:00+05:30")
        ),),
    )
    base = _gates("k12_school", legal=legal)
    return _mutate(base, ("compliance", "notices_by_lang", "en", "signed_pdf"),
                   {"storage_key": "onboarding/consent.pdf", "sha256": VALID_SHA})


def test_hash_is_lowercase_hex_and_repeatable():
    digest = _hash(_hash_base())
    assert len(digest) == 64
    assert all(ch in "0123456789abcdef" for ch in digest)
    assert digest == _hash(_hash_base())


@pytest.mark.parametrize("path,value", [
    (("legal", "assets", "logo", "storage_key"), "other/logo.png"),
    (("legal", "assets", "seal", "storage_key"), "other/seal.png"),
    (("legal", "signatory", "signature_asset", "storage_key"), "other/sign.png"),
    (("compliance", "msa_ref", "storage_key"), "other/msa.pdf"),
    (("compliance", "dpa_ref", "storage_key"), "other/dpa.pdf"),
    (("compliance", "notices_by_lang", "en", "signed_pdf", "storage_key"), "other/consent.pdf"),
    (("comms", "domain", "attestation", "verified_at"), datetime(2020, 1, 1, tzinfo=timezone.utc)),
])
def test_hash_ignores_volatile_metadata(path, value):
    base = _hash_base()
    assert _hash(_mutate(base, path, value)) == _hash(base)


@pytest.mark.parametrize("path", [
    ("legal", "assets", "logo", "sha256"),
    ("legal", "assets", "seal", "sha256"),
    ("legal", "signatory", "signature_asset", "sha256"),
    ("compliance", "msa_ref", "sha256"),
    ("compliance", "order_form_ref", "sha256"),
    ("compliance", "dpa_ref", "sha256"),
    ("compliance", "notices_by_lang", "en", "signed_pdf", "sha256"),
])
def test_hash_changes_when_asset_digest_changes(path):
    base = _hash_base()
    changed = _mutate(base, path, "b" * 64)
    assert _hash(changed) != _hash(base)


@pytest.mark.parametrize("path", [
    ("compliance", "dpa_accepted_at"),
    ("governance", "attested_at"),
    ("legal", "pending_exceptions", 0, "approved_at"),
])
def test_hash_normalizes_equivalent_timestamps(path):
    base = _hash_base()
    later_offset = datetime.fromisoformat("2026-12-06T17:30:00+05:30")
    utc_form = datetime.fromisoformat("2026-12-06T12:00:00+00:00")
    assert _hash(_mutate(base, path, later_offset)) == _hash(_mutate(base, path, utc_form))


def test_hash_ignores_collection_order_and_numeric_form():
    base = _hash_base()
    reordered = base.model_dump()
    reordered["financial"]["firms"] = list(reversed(reordered["financial"]["firms"]))
    reordered["financial"]["counters"] = list(reversed(reordered["financial"]["counters"]))
    reordered["financial"]["policies"]["concession_ceiling"] = Decimal("50000.00")
    reordered["compliance"]["notices_by_lang"] = dict(
        reversed(list(reordered["compliance"]["notices_by_lang"].items()))
    )
    reordered["comms"]["sms"]["dlt_template_ids"] = tuple(
        reversed(reordered["comms"]["sms"]["dlt_template_ids"])
    )
    assert _hash(OnboardingGatesPayload.model_validate(reordered)) == _hash(base)
    assert _hash(_mutate(base, ("financial", "policies", "concession_ceiling"),
                         Decimal("50000"))) == _hash(base)


@pytest.mark.parametrize("path,value", [
    (("legal", "pan"), "ZZZZZ9999Z"),
    (("compliance", "grievance_officer", "sla_days"), 45),
    (("financial", "counters", 0, "last_used"), 999),
    (("comms", "sms", "dlt_pe_tm_chain_id"), "OTHER-CHAIN"),
    (("governance", "academic_owner", "email"), "other@school.edu"),
])
def test_hash_changes_with_any_logical_field(path, value):
    base = _hash_base()
    assert _hash(_mutate(base, path, value)) != _hash(base)


def test_canonical_json_binds_asset_sha_and_excludes_storage_key():
    base = _hash_base()
    canonical = canonical_onboarding_payload(base)
    assert "storage_key" not in canonical_onboarding_json(base)
    assert canonical["legal"]["assets"]["logo"]["sha256"] == VALID_SHA
    assert canonical["compliance"]["dpa_ref"]["sha256"] == VALID_SHA
