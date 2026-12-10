"""Pure Gate 1 (Legal & Statutory) and Gate 2 (DPDP & Compliance) validation.

No DB, network, clock reads or side effects. Every input is a typed Pydantic
model and every output is a frozen dataclass. Dates are injected by the caller
so results are deterministic and testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Final, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field

from app.core.tenant_lifecycle import ARCHETYPES
from app.services.onboarding.constants import (
    CUSTOM_SIGNATORY_DESIGNATION_ALLOWED,
    DOMAIN_MODES,
    EMAIL_MODES,
    GRIEVANCE_MAX_SLA_DAYS,
    GSTIN_REGEX,
    ONBOARDING_SERIES_KEYS,
    PAN_REGEX,
    RAW_SECRET_PATTERNS,
    RETENTION_BUCKETS,
    RETENTION_FLOORS,
    SIGNATORY_DESIGNATIONS,
    STATE_PRIMARY_LANGUAGES,
    SUPPORTED_NOTICE_LANGUAGES,
    VAULT_REF_REGEX,
)

_SHA256: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")

PENDING_ALLOWED_FIELDS: Final[frozenset[str]] = frozenset(
    {"udise_plus", "board_affiliation_no", "state_recognition_no",
     "aishe_code", "regulatory_approval_id"}
)
TECHNICAL_REGULATORY_BODIES: Final[frozenset[str]] = frozenset(
    {"aicte", "pci", "bci", "nmc"}
)
GENERAL_DEGREE_REGULATORY_BODIES: Final[frozenset[str]] = frozenset(
    {"ugc", "state_council", "university"}
)
COACHING_REGISTRATION_AUTHORITIES: Final[frozenset[str]] = frozenset(
    {"company", "llp", "shop_establishment", "udyam"}
)
LEGAL_ENTITY_TYPES: Final[frozenset[str]] = frozenset(
    {"trust", "society", "section8_company", "company", "llp", "proprietorship"}
)

GATE: Final[str] = "legal"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AssetDigestRef(_Strict):
    """Object-storage reference plus the digest that binds it to the snapshot."""

    storage_key: str = Field(min_length=1)
    sha256: str = Field(min_length=1)


class OnboardingAssetsPayload(_Strict):
    logo: AssetDigestRef
    letterhead: AssetDigestRef
    seal: AssetDigestRef


class PendingExceptionPayload(_Strict):
    field: str = Field(min_length=1)
    expected_by: date
    evidence_ref: str = Field(min_length=1)
    approved_by: str = Field(min_length=1)
    approved_at: datetime


class SignatoryPayload(_Strict):
    name: str = Field(min_length=1)
    designation: str = Field(min_length=1)
    custom_designation: str | None = None
    signature_asset: AssetDigestRef


class GovtCodesPayload(_Strict):
    udise_plus: str | None = None
    board_name: str | None = None
    board_affiliation_no: str | None = None
    school_code: str | None = None
    state_recognition_no: str | None = None
    aishe_code: str | None = None
    regulatory_body: str | None = None
    regulatory_approval_id: str | None = None
    affiliating_university_code: str | None = None
    autonomous_status: bool = False
    not_applicable: tuple[str, ...] = ()


class LegalGatePayload(_Strict):
    entity_type: str = Field(min_length=1)
    legal_name: str = Field(min_length=1)
    registration_no: str = Field(min_length=1)
    registration_authority: str | None = None
    pan: str = Field(min_length=1)
    gstin: str | None = None
    gst_exempt_below_threshold: bool = False
    gstin_covered_by_firms: bool = False
    govt_codes: GovtCodesPayload
    signatory: SignatoryPayload
    assets: OnboardingAssetsPayload
    pending_exceptions: tuple[PendingExceptionPayload, ...] = ()


@dataclass(frozen=True, slots=True)
class GateIssue:
    gate: str
    code: str
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class GateValidationResult:
    valid: bool
    issues: tuple[GateIssue, ...]
    has_pending_exceptions: bool


def _issue(code: str, field: str, message: str) -> GateIssue:
    return GateIssue(gate=GATE, code=code, field=field, message=message)


def _present(value: str | None) -> bool:
    return bool(value and value.strip())


def _asset_ok(issue_list: list[GateIssue], label: str, asset: AssetDigestRef) -> None:
    if not _SHA256.fullmatch(asset.sha256):
        issue_list.append(
            _issue("ASSET_SHA256_INVALID", f"assets.{label}",
                   "Asset sha256 must be a 64-character lowercase hex digest")
        )


def validate_legal_gate(
    payload: LegalGatePayload,
    *,
    archetype: str,
    has_taxable_heads: bool = False,
    today: date,
) -> GateValidationResult:
    """Validate Gate 1 deterministically. ``today`` must be supplied by caller."""
    issues: list[GateIssue] = []

    if archetype not in ARCHETYPES:
        issues.append(_issue("UNKNOWN_ARCHETYPE", "archetype", f"Unknown archetype {archetype!r}"))

    # Universal identity checks.
    if payload.entity_type not in LEGAL_ENTITY_TYPES:
        issues.append(_issue("ENTITY_TYPE_INVALID", "entity_type", "Unsupported legal entity type"))
    if not _present(payload.legal_name):
        issues.append(_issue("LEGAL_NAME_REQUIRED", "legal_name", "Legal name is required"))
    if not _present(payload.registration_no):
        issues.append(_issue("REGISTRATION_NO_REQUIRED", "registration_no", "Registration number is required"))
    if not PAN_REGEX.fullmatch(payload.pan):
        issues.append(_issue("PAN_INVALID", "pan", "PAN must be ABCDE1234F format"))

    # Signatory: known designation or an explicit custom one.
    if not _present(payload.signatory.name):
        issues.append(_issue("SIGNATORY_NAME_REQUIRED", "signatory.name", "Signatory name is required"))
    known_designation = payload.signatory.designation in SIGNATORY_DESIGNATIONS
    if not known_designation and not (
        CUSTOM_SIGNATORY_DESIGNATION_ALLOWED and _present(payload.signatory.custom_designation)
    ):
        issues.append(
            _issue("SIGNATORY_DESIGNATION_INVALID", "signatory.designation",
                   "Designation must be locked or supplied as a custom designation")
        )
    _asset_ok(issues, "signature", payload.signatory.signature_asset)

    # Official assets.
    for label, asset in (
        ("logo", payload.assets.logo),
        ("letterhead", payload.assets.letterhead),
        ("seal", payload.assets.seal),
    ):
        _asset_ok(issues, label, asset)

    # Pending statutory exceptions. Only approved, future-dated code fields count.
    accepted_pending: set[str] = set()
    for index, exc in enumerate(payload.pending_exceptions):
        field_path = f"pending_exceptions[{index}]"
        if exc.field not in PENDING_ALLOWED_FIELDS:
            issues.append(_issue("PENDING_EXCEPTION_FORBIDDEN_FIELD", f"{field_path}.field",
                                 f"Pending exception not allowed for {exc.field!r}"))
            continue
        if exc.expected_by <= today:
            issues.append(_issue("PENDING_EXCEPTION_EXPIRED", f"{field_path}.expected_by",
                                 "expected_by must be in the future"))
            continue
        if not _present(exc.evidence_ref):
            issues.append(_issue("PENDING_EXCEPTION_EVIDENCE_REQUIRED", f"{field_path}.evidence_ref",
                                 "Evidence reference is required"))
            continue
        if not _present(exc.approved_by) or exc.approved_at is None:
            issues.append(_issue("PENDING_EXCEPTION_APPROVAL_REQUIRED", field_path,
                                 "Platform approval (approved_by/approved_at) is required"))
            continue
        accepted_pending.add(exc.field)

    def require_code(value: str | None, field: str, label: str) -> None:
        if not _present(value) and field not in accepted_pending:
            issues.append(_issue("STATUTORY_CODE_REQUIRED", f"govt_codes.{field}",
                                 f"{label} is required"))

    codes = payload.govt_codes
    is_k12 = archetype == "k12_school"
    is_engineering = archetype == "engineering_college"
    is_university = archetype == "university"  # general degree college in this build
    is_coaching = archetype == "coaching_center"
    is_higher_ed = is_engineering or is_university

    if is_k12:
        for field, label in (
            ("udise_plus", "UDISE+ code"),
            ("board_name", "Board name"),
            ("board_affiliation_no", "Board affiliation number"),
            ("school_code", "School code"),
            ("state_recognition_no", "State recognition number"),
        ):
            require_code(getattr(codes, field), field, label)

    if is_higher_ed:
        require_code(codes.aishe_code, "aishe_code", "AISHE code")
        if not _present(codes.regulatory_body):
            issues.append(_issue("REGULATORY_BODY_REQUIRED", "govt_codes.regulatory_body",
                                 "Regulatory body is required"))
        elif is_engineering and codes.regulatory_body not in TECHNICAL_REGULATORY_BODIES:
            issues.append(_issue("REGULATORY_BODY_INVALID", "govt_codes.regulatory_body",
                                 "Engineering/technical colleges require a technical regulator"))
        elif is_university and codes.regulatory_body not in GENERAL_DEGREE_REGULATORY_BODIES:
            issues.append(_issue("REGULATORY_BODY_INVALID", "govt_codes.regulatory_body",
                                 "General degree colleges require UGC/state council/university"))
        require_code(codes.regulatory_approval_id, "regulatory_approval_id",
                     "Regulatory approval ID")
        if not _present(codes.affiliating_university_code) and not codes.autonomous_status:
            issues.append(
                _issue("AFFILIATION_REQUIRED", "govt_codes.affiliating_university_code",
                       "Affiliating university code or autonomous status is required")
            )

    if is_coaching:
        if payload.registration_authority not in COACHING_REGISTRATION_AUTHORITIES:
            issues.append(
                _issue("REGISTRATION_AUTHORITY_INVALID", "registration_authority",
                       "Coaching registration must be Company/LLP/Shop & Establishment/Udyam")
            )
        required_na = frozenset({"udise_plus", "aishe_code", "aicte"})
        missing_na = required_na - set(codes.not_applicable)
        # not_applicable is documentation for these fields; never force the codes.
        if missing_na:
            issues.append(
                _issue("NOT_APPLICABLE_CODES_UNDECLARED", "govt_codes.not_applicable",
                       "Coaching centers must declare UDISE+/AISHE/AICTE as not applicable")
            )

    # GSTIN: validate when present, require for taxable heads unless covered elsewhere.
    if payload.gstin is not None:
        if not GSTIN_REGEX.fullmatch(payload.gstin):
            issues.append(_issue("GSTIN_INVALID", "gstin", "GSTIN format is invalid"))
    if has_taxable_heads and not payload.gstin and not payload.gstin_covered_by_firms:
        exempt_coaching = is_coaching and payload.gst_exempt_below_threshold
        if not exempt_coaching:
            issues.append(_issue("GSTIN_REQUIRED", "gstin", "GSTIN is required for taxable heads"))

    return GateValidationResult(
        valid=not issues,
        issues=tuple(issues),
        has_pending_exceptions=bool(accepted_pending),
    )


# ── Gate 2: DPDP & Compliance ───────────────────────────────────────────────
COMPLIANCE_GATE: Final[str] = "compliance"
_EMAIL: Final[re.Pattern[str]] = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_PHONE: Final[re.Pattern[str]] = re.compile(r"^[0-9+\-\s]{7,20}$")


class GrievanceOfficerPayload(_Strict):
    name: str = ""
    email: str = ""
    phone: str = ""
    address: str = ""
    sla_days: int = 0


class BreachEscalationPayload(_Strict):
    name: str = ""
    email: str = ""
    phone: str = ""


class ConsentNoticePayload(_Strict):
    version: str = ""
    body_text: str = ""
    signed_pdf: AssetDigestRef | None = None


class RetentionPolicyPayload(_Strict):
    processing_logs: int | str = 0
    financial_tax: int | str = 0
    contracts: int | str = 0
    academic_tc: int | str = 0


class ComplianceGatePayload(_Strict):
    msa_ref: AssetDigestRef | None = None
    order_form_ref: AssetDigestRef | None = None
    dpa_ref: AssetDigestRef | None = None
    dpa_accepted: bool = False
    dpa_signatory: str = ""
    dpa_accepted_at: datetime | None = None
    grievance_officer: GrievanceOfficerPayload
    breach_escalation: BreachEscalationPayload | None = None
    notices_by_lang: dict[str, ConsentNoticePayload] = Field(default_factory=dict)
    retention: RetentionPolicyPayload


def resolved_breach_escalation(
    payload: ComplianceGatePayload,
) -> BreachEscalationPayload:
    """Resolve the breach contact, defaulting to the Grievance Officer."""
    if payload.breach_escalation is not None:
        return payload.breach_escalation
    officer = payload.grievance_officer
    return BreachEscalationPayload(name=officer.name, email=officer.email, phone=officer.phone)


def _compliance_issue(code: str, field: str, message: str) -> GateIssue:
    return GateIssue(gate=COMPLIANCE_GATE, code=code, field=field, message=message)


def _check_asset_digest(
    issue_list: list[GateIssue], field: str, asset: AssetDigestRef | None
) -> None:
    if asset is None:
        issue_list.append(_compliance_issue("ASSET_REQUIRED", field, "Signed asset reference is required"))
    elif not _SHA256.fullmatch(asset.sha256):
        issue_list.append(
            _compliance_issue("ASSET_SHA256_INVALID", field,
                              "Asset sha256 must be a 64-character lowercase hex digest")
        )


def _check_contact(
    issue_list: list[GateIssue], prefix: str, name: str, email: str, phone: str
) -> None:
    if not _present(name):
        issue_list.append(_compliance_issue("CONTACT_NAME_REQUIRED", f"{prefix}.name", "Name is required"))
    if not _EMAIL.fullmatch(email):
        issue_list.append(_compliance_issue("CONTACT_EMAIL_INVALID", f"{prefix}.email", "Valid email is required"))
    if not _PHONE.fullmatch(phone):
        issue_list.append(_compliance_issue("CONTACT_PHONE_INVALID", f"{prefix}.phone", "Valid phone is required"))


def _retention_ok(value: int | str, floor: int) -> bool:
    if value == "permanent":
        return True
    return isinstance(value, int) and value in RETENTION_BUCKETS and value >= floor


def validate_compliance_gate(
    payload: ComplianceGatePayload, *, state: str
) -> GateValidationResult:
    """Validate Gate 2 deterministically. No clock reads or I/O."""
    issues: list[GateIssue] = []

    # Signed contracts and DPA acceptance.
    for field, asset in (
        ("msa_ref", payload.msa_ref),
        ("order_form_ref", payload.order_form_ref),
        ("dpa_ref", payload.dpa_ref),
    ):
        _check_asset_digest(issues, field, asset)
    if payload.dpa_accepted is not True:
        issues.append(_compliance_issue("DPA_NOT_ACCEPTED", "dpa_accepted", "DPA acceptance is required"))
    if not _present(payload.dpa_signatory):
        issues.append(_compliance_issue("DPA_SIGNATORY_REQUIRED", "dpa_signatory", "DPA signatory is required"))
    if payload.dpa_accepted_at is None or payload.dpa_accepted_at.tzinfo is None \
            or payload.dpa_accepted_at.utcoffset() is None:
        issues.append(
            _compliance_issue("DPA_ACCEPTED_AT_NAIVE", "dpa_accepted_at",
                              "DPA acceptance timestamp must be timezone-aware")
        )

    # Grievance officer and optional breach escalation contact.
    officer = payload.grievance_officer
    _check_contact(issues, "grievance_officer", officer.name, officer.email, officer.phone)
    if not _present(officer.address):
        issues.append(_compliance_issue("GRIEVANCE_ADDRESS_REQUIRED", "grievance_officer.address",
                                        "Postal address is required"))
    if not 1 <= officer.sla_days <= GRIEVANCE_MAX_SLA_DAYS:
        issues.append(_compliance_issue("GRIEVANCE_SLA_INVALID", "grievance_officer.sla_days",
                                        "SLA must be between 1 and 90 days"))
    if payload.breach_escalation is not None:
        contact = payload.breach_escalation
        _check_contact(issues, "breach_escalation", contact.name, contact.email, contact.phone)

    # Consent notices: en + primary state language, no unknown keys.
    if state not in STATE_PRIMARY_LANGUAGES:
        issues.append(_compliance_issue("STATE_UNKNOWN", "state", f"Unknown state {state!r}"))
    else:
        required = {"en", STATE_PRIMARY_LANGUAGES[state]}
        for language in sorted(required):
            if language not in payload.notices_by_lang:
                issues.append(_compliance_issue("NOTICE_LANG_REQUIRED", f"notices_by_lang.{language}",
                                                f"Consent notice in {language} is required"))
    for language, notice in payload.notices_by_lang.items():
        if language not in SUPPORTED_NOTICE_LANGUAGES:
            issues.append(_compliance_issue("NOTICE_LANG_UNSUPPORTED", f"notices_by_lang.{language}",
                                            "Unsupported notice language"))
        if not _present(notice.version):
            issues.append(_compliance_issue("NOTICE_VERSION_REQUIRED", f"notices_by_lang.{language}.version",
                                            "Notice version is required"))
        if not _present(notice.body_text):
            issues.append(_compliance_issue("NOTICE_BODY_REQUIRED", f"notices_by_lang.{language}.body_text",
                                            "Notice body text is required"))
        if notice.signed_pdf is not None:
            _check_asset_digest(issues, f"notices_by_lang.{language}.signed_pdf", notice.signed_pdf)

    # Retention values and statutory floors.
    for field, floor in (
        ("processing_logs", RETENTION_FLOORS["processing_logs"]),
        ("financial_tax", RETENTION_FLOORS["financial_tax"]),
        ("contracts", RETENTION_FLOORS["contracts"]),
        ("academic_tc", RETENTION_FLOORS["academic_tc"]),
    ):
        value = getattr(payload.retention, field)
        if field == "academic_tc":
            if value != "permanent":
                issues.append(_compliance_issue("RETENTION_FLOOR_VIOLATION", f"retention.{field}",
                                                "Academic/TC registers must be permanent"))
            continue
        assert isinstance(floor, int)
        if value not in RETENTION_BUCKETS and value != "permanent":
            issues.append(_compliance_issue("RETENTION_BUCKET_INVALID", f"retention.{field}",
                                            "Retention value is not an allowed bucket"))
        elif not _retention_ok(value, floor):
            issues.append(_compliance_issue("RETENTION_FLOOR_VIOLATION", f"retention.{field}",
                                            "Retention value is below the statutory floor"))

    return GateValidationResult(
        valid=not issues,
        issues=tuple(issues),
        has_pending_exceptions=False,
    )


# ── Gate 3: Financial firms, per-firm GSTIN and starting counters ──────────
FINANCIAL_GATE: Final[str] = "financial"
SERIES_PREFIX_MAX_LENGTH: Final[int] = 20  # document_series.prefix is String(20)
SERIES_PREFIX_REGEX: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9][A-Z0-9-]{0,19}$")
FIRM_CODE_REGEX: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,39}$")


class VaultSecretRef(_Strict):
    provider: Literal["gcp_secret_manager", "aws_secrets_manager", "env_local", "vault"]
    ref: str = ""
    public_meta: dict[str, str] = Field(default_factory=dict)


class FeeFirmPayload(_Strict):
    code: str = ""
    name: str = ""
    taxable: bool = False
    gstin: str | None = None
    bank_ref: VaultSecretRef | None = None
    gateway_ref: VaultSecretRef | None = None


class StartingCounterPayload(_Strict):
    series_key: str = ""
    last_used: int = -1
    prefix: str = ""

    @property
    def computed_next_value(self) -> int:
        """Decision 37: paper last-used + 1, with no clock or I/O."""
        return self.last_used + 1


class FinancialPoliciesPayload(_Strict):
    fiscal_year_start_month: int = 4
    late_fee_rule: str = ""
    concession_ceiling: Decimal = Decimal("0")
    refund_policy: str = ""


class FinancialGatePayload(_Strict):
    firms: tuple[FeeFirmPayload, ...] = ()
    default_gstin: str | None = None
    counters: tuple[StartingCounterPayload, ...] = ()
    policies: FinancialPoliciesPayload


def _financial_issue(code: str, field: str, message: str) -> GateIssue:
    return GateIssue(gate=FINANCIAL_GATE, code=code, field=field, message=message)


def _secret_is_raw(value: str) -> bool:
    return any(pattern.search(value) for pattern in RAW_SECRET_PATTERNS)


def _check_vault_ref(issue_list: list[GateIssue], field: str, secret: VaultSecretRef) -> None:
    if not VAULT_REF_REGEX.fullmatch(secret.ref):
        issue_list.append(_financial_issue("VAULT_REF_INVALID", f"{field}.ref",
                                          "Secret ref must be an allowlisted vault URI"))
    if _secret_is_raw(secret.ref):
        issue_list.append(_financial_issue("RAW_SECRET_DETECTED", f"{field}.ref",
                                          "Raw secret must never be pasted into a ref"))
    for key, value in secret.public_meta.items():
        if _secret_is_raw(key) or _secret_is_raw(value):
            issue_list.append(_financial_issue("RAW_SECRET_DETECTED", f"{field}.public_meta",
                                              "public_meta must not contain raw secrets"))


def counter_projection(
    payload: FinancialGatePayload,
) -> Mapping[str, tuple[str, int]]:
    """Pure projection used by publish (P2-T7) to seed document_series."""
    return MappingProxyType(
        {counter.series_key: (counter.prefix, counter.computed_next_value)
         for counter in payload.counters}
    )


def financial_gstin_coverage(payload: FinancialGatePayload) -> bool:
    """True when taxable firms exist and every one carries a valid GSTIN."""
    taxable = [firm for firm in payload.firms if firm.taxable]
    return bool(taxable) and all(
        firm.gstin is not None and bool(GSTIN_REGEX.fullmatch(firm.gstin))
        for firm in taxable
    )


def validate_financial_gate(payload: FinancialGatePayload) -> GateValidationResult:
    """Validate Gate 3 deterministically. No clock, DB or network access."""
    issues: list[GateIssue] = []

    # Firms: one tax-exempt tuition firm, unique codes, per-firm GSTIN.
    if not payload.firms:
        issues.append(_financial_issue("FIRM_REQUIRED", "firms", "At least one fee firm is required"))
    if not any(not firm.taxable for firm in payload.firms):
        issues.append(_financial_issue("EXEMPT_FIRM_REQUIRED", "firms",
                                       "At least one tax-exempt tuition firm is required"))

    seen_codes: set[str] = set()
    for index, firm in enumerate(payload.firms):
        path = f"firms[{index}]"
        normalized = firm.code.strip().upper()
        if not FIRM_CODE_REGEX.fullmatch(firm.code.strip()):
            issues.append(_financial_issue("FIRM_CODE_INVALID", f"{path}.code",
                                           "Firm code must be a 2-40 char safe identifier"))
        if normalized in seen_codes:
            issues.append(_financial_issue("FIRM_CODE_DUPLICATE", f"{path}.code",
                                           "Firm codes must be unique case-insensitively"))
        seen_codes.add(normalized)
        if not _present(firm.name):
            issues.append(_financial_issue("FIRM_NAME_REQUIRED", f"{path}.name",
                                           "Firm name is required"))
        if firm.taxable and not _present(firm.gstin):
            issues.append(_financial_issue("FIRM_GSTIN_REQUIRED", f"{path}.gstin",
                                           "Taxable firms must carry their own GSTIN"))
        if firm.gstin is not None and not GSTIN_REGEX.fullmatch(firm.gstin):
            issues.append(_financial_issue("GSTIN_INVALID", f"{path}.gstin",
                                           "GSTIN format is invalid"))
        if firm.bank_ref is not None:
            _check_vault_ref(issues, f"{path}.bank_ref", firm.bank_ref)
        if firm.gateway_ref is not None:
            _check_vault_ref(issues, f"{path}.gateway_ref", firm.gateway_ref)

    if payload.default_gstin is not None and not GSTIN_REGEX.fullmatch(payload.default_gstin):
        issues.append(_financial_issue("GSTIN_INVALID", "default_gstin",
                                       "Default GSTIN format is invalid"))

    # Starting counters: all four series keys exactly once.
    seen_series: set[str] = set()
    for index, counter in enumerate(payload.counters):
        path = f"counters[{index}]"
        if counter.series_key not in ONBOARDING_SERIES_KEYS:
            issues.append(_financial_issue("COUNTER_SERIES_UNKNOWN", f"{path}.series_key",
                                           f"Unknown series key {counter.series_key!r}"))
        if counter.series_key in seen_series:
            issues.append(_financial_issue("COUNTER_SERIES_DUPLICATE", f"{path}.series_key",
                                           "Each series key must appear exactly once"))
        seen_series.add(counter.series_key)
        if counter.last_used < 0:
            issues.append(_financial_issue("COUNTER_LAST_USED_INVALID", f"{path}.last_used",
                                           "last_used must be >= 0"))
        if not _present(counter.prefix) or len(counter.prefix) > SERIES_PREFIX_MAX_LENGTH \
                or not SERIES_PREFIX_REGEX.fullmatch(counter.prefix):
            issues.append(_financial_issue("COUNTER_PREFIX_INVALID", f"{path}.prefix",
                                           "Prefix must be 1-20 uppercase alphanumeric/hyphen chars"))
    for key in ONBOARDING_SERIES_KEYS:
        if key not in seen_series:
            issues.append(_financial_issue("COUNTER_SERIES_MISSING", "counters",
                                           f"Missing starting counter for {key}"))

    # Financial policies.
    policies = payload.policies
    if not 1 <= policies.fiscal_year_start_month <= 12:
        issues.append(_financial_issue("POLICY_MONTH_INVALID", "policies.fiscal_year_start_month",
                                       "Fiscal year start month must be 1-12"))
    if not _present(policies.late_fee_rule):
        issues.append(_financial_issue("POLICY_LATE_FEE_REQUIRED", "policies.late_fee_rule",
                                       "Late fee rule is required"))
    if not policies.concession_ceiling.is_finite() or policies.concession_ceiling < 0:
        issues.append(_financial_issue("POLICY_CONCESSION_INVALID", "policies.concession_ceiling",
                                       "Concession ceiling must be a finite non-negative amount"))
    if not _present(policies.refund_policy):
        issues.append(_financial_issue("POLICY_REFUND_REQUIRED", "policies.refund_policy",
                                       "Refund policy is required"))

    return GateValidationResult(
        valid=not issues,
        issues=tuple(issues),
        has_pending_exceptions=False,
    )


# ── Gate 4: White-label domain, TRAI DLT and secret guards ──────────────────
COMMS_GATE: Final[str] = "comms"
_FQDN: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_SENDER_HEADER: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9]{6}$")


class RawSecretRejectedError(ValueError):
    """Raised before any DB write or log line when a raw credential is pasted.

    The message is deliberately generic: it must never echo the supplied value.
    """

    code: Final[str] = "RAW_SECRET_REJECTED"

    def __init__(self) -> None:
        super().__init__("RAW_SECRET_REJECTED: use an allowlisted vault reference")


def assert_no_raw_secret(value: str) -> None:
    """Fail closed on raw keys before storing or logging anything."""
    if not VAULT_REF_REGEX.fullmatch(value) or _secret_is_raw(value):
        raise RawSecretRejectedError()


class ChannelAttestationPayload(_Strict):
    status: Literal["attested", "verified", "not_applicable", "pending"]
    verification_mode: Literal["operator_attested", "automated"]
    verified_by: str = ""
    verified_at: datetime | None = None
    evidence_ref: str = ""


class DomainConfigPayload(_Strict):
    mode: str = ""
    host: str | None = None
    dns_attested: bool = False
    tls_attested: bool = False
    evidence_ref: str | None = None
    attestation: ChannelAttestationPayload | None = None


class SmsDltConfigPayload(_Strict):
    enabled: bool = False
    dlt_entity_id: str = ""
    dlt_sender_header: str = ""
    dlt_template_ids: tuple[str, ...] = ()
    dlt_pe_tm_chain_id: str = ""
    dlt_pe_tm_chain_approved: bool = False
    sms_disabled_attested: bool = False
    attestation: ChannelAttestationPayload | None = None


class WabaConfigPayload(_Strict):
    enabled: bool = False
    ref: VaultSecretRef | None = None


class CommsGatePayload(_Strict):
    domain: DomainConfigPayload
    email_mode: str = ""
    smtp_ref: VaultSecretRef | None = None
    spf_dkim_attested: bool = False
    sms: SmsDltConfigPayload
    waba: WabaConfigPayload


def _comms_issue(code: str, field: str, message: str) -> GateIssue:
    return GateIssue(gate=COMMS_GATE, code=code, field=field, message=message)


def _attestation_ok(issue_list: list[GateIssue], field: str, attestation: ChannelAttestationPayload) -> None:
    if attestation.verified_at is None or attestation.verified_at.tzinfo is None \
            or attestation.verified_at.utcoffset() is None:
        issue_list.append(_comms_issue("ATTESTATION_VERIFIED_AT_NAIVE", f"{field}.verified_at",
                                       "Attestation timestamp must be timezone-aware"))
    if attestation.status in ("attested", "verified"):
        if not _present(attestation.verified_by):
            issue_list.append(_comms_issue("ATTESTATION_VERIFIED_BY_REQUIRED", f"{field}.verified_by",
                                           "Attestation verifier is required"))
        if not _present(attestation.evidence_ref):
            issue_list.append(_comms_issue("ATTESTATION_EVIDENCE_REQUIRED", f"{field}.evidence_ref",
                                           "Attestation evidence reference is required"))


def _check_comms_vault_ref(
    issue_list: list[GateIssue], field: str, secret: VaultSecretRef | None
) -> None:
    if secret is None:
        issue_list.append(_comms_issue("VAULT_REF_REQUIRED", field, "Vault reference is required"))
        return
    if not VAULT_REF_REGEX.fullmatch(secret.ref):
        issue_list.append(_comms_issue("VAULT_REF_INVALID", f"{field}.ref",
                                       "Secret ref must be an allowlisted vault URI"))
    if _secret_is_raw(secret.ref):
        issue_list.append(_comms_issue("RAW_SECRET_DETECTED", f"{field}.ref",
                                       "Raw secret must never be pasted into a ref"))
    for key, value in secret.public_meta.items():
        if _secret_is_raw(key) or _secret_is_raw(value):
            issue_list.append(_comms_issue("RAW_SECRET_DETECTED", f"{field}.public_meta",
                                           "public_meta must not contain raw secrets"))


def validate_comms_gate(payload: CommsGatePayload) -> GateValidationResult:
    """Validate Gate 4 deterministically. No clock, DB or network access."""
    issues: list[GateIssue] = []

    # Domain applicability modes.
    if payload.domain.mode not in DOMAIN_MODES:
        issues.append(_comms_issue("DOMAIN_MODE_INVALID", "domain.mode", "Unknown domain mode"))
    elif payload.domain.mode == "custom_domain":
        host = payload.domain.host or ""
        if not _FQDN.fullmatch(host):
            issues.append(_comms_issue("DOMAIN_HOST_INVALID", "domain.host",
                                       "Custom domain must be a bare FQDN without scheme, path or port"))
        if not payload.domain.dns_attested:
            issues.append(_comms_issue("DOMAIN_DNS_UNATTESTED", "domain.dns_attested",
                                       "DNS attestation is required for a custom domain"))
        if not payload.domain.tls_attested:
            issues.append(_comms_issue("DOMAIN_TLS_UNATTESTED", "domain.tls_attested",
                                       "TLS attestation is required for a custom domain"))
        if not _present(payload.domain.evidence_ref):
            issues.append(_comms_issue("DOMAIN_EVIDENCE_REQUIRED", "domain.evidence_ref",
                                       "Evidence reference is required for a custom domain"))
    if payload.domain.attestation is not None:
        _attestation_ok(issues, "domain.attestation", payload.domain.attestation)

    # Email applicability modes.
    if payload.email_mode not in EMAIL_MODES:
        issues.append(_comms_issue("EMAIL_MODE_INVALID", "email_mode", "Unknown email mode"))
    elif payload.email_mode == "custom_smtp":
        _check_comms_vault_ref(issues, "smtp_ref", payload.smtp_ref)
        if not payload.spf_dkim_attested:
            issues.append(_comms_issue("SPF_DKIM_UNATTESTED", "spf_dkim_attested",
                                       "SPF/DKIM attestation is required for custom SMTP"))

    # TRAI DLT: PE-TM chain binding is mandatory when SMS is enabled.
    sms = payload.sms
    if sms.enabled:
        if not _present(sms.dlt_entity_id):
            issues.append(_comms_issue("DLT_ENTITY_REQUIRED", "sms.dlt_entity_id",
                                       "DLT entity ID is required"))
        if not _SENDER_HEADER.fullmatch(sms.dlt_sender_header):
            issues.append(_comms_issue("DLT_SENDER_HEADER_INVALID", "sms.dlt_sender_header",
                                       "Sender header must be exactly 6 alphanumeric characters"))
        if not sms.dlt_template_ids or any(not _present(value) for value in sms.dlt_template_ids):
            issues.append(_comms_issue("DLT_TEMPLATES_REQUIRED", "sms.dlt_template_ids",
                                       "At least one non-empty approved template ID is required"))
        if not _present(sms.dlt_pe_tm_chain_id):
            issues.append(_comms_issue("DLT_PE_TM_CHAIN_REQUIRED", "sms.dlt_pe_tm_chain_id",
                                       "PE-TM chain ID is required"))
        if not sms.dlt_pe_tm_chain_approved:
            issues.append(_comms_issue("DLT_PE_TM_CHAIN_NOT_APPROVED", "sms.dlt_pe_tm_chain_approved",
                                       "TRAI PE-TM chain binding approval is mandatory"))
    elif not sms.sms_disabled_attested:
        issues.append(_comms_issue("SMS_DISABLED_UNATTESTED", "sms.sms_disabled_attested",
                                   "Disabled SMS must be explicitly attested"))
    if sms.attestation is not None:
        _attestation_ok(issues, "sms.attestation", sms.attestation)

    # WhatsApp Business reference.
    if payload.waba.enabled:
        _check_comms_vault_ref(issues, "waba.ref", payload.waba.ref)

    return GateValidationResult(
        valid=not issues,
        issues=tuple(issues),
        has_pending_exceptions=False,
    )


# ── Gate 5: Governance and the composite entrypoint ────────────────────────
GOVERNANCE_GATE: Final[str] = "governance"
ALL_GATES_GATE: Final[str] = "all_gates"
_ONBOARDING_MODES: Final[frozenset[str]] = frozenset({"new", "update", "subscription"})


class OwnerContactPayload(_Strict):
    name: str = ""
    email: str = ""


class GovernanceGatePayload(_Strict):
    academic_owner: OwnerContactPayload
    accounts_owner: OwnerContactPayload
    single_owner_attested: bool = False
    attested_by: str = ""
    attested_at: datetime | None = None


class OnboardingGatesPayload(_Strict):
    legal: LegalGatePayload
    compliance: ComplianceGatePayload
    financial: FinancialGatePayload
    comms: CommsGatePayload
    governance: GovernanceGatePayload


def _governance_issue(code: str, field: str, message: str) -> GateIssue:
    return GateIssue(gate=GOVERNANCE_GATE, code=code, field=field, message=message)


def _all_issue(code: str, field: str, message: str) -> GateIssue:
    return GateIssue(gate=ALL_GATES_GATE, code=code, field=field, message=message)


def validate_governance_gate(payload: GovernanceGatePayload) -> GateValidationResult:
    """Validate Gate 5 deterministically. No clock reads or I/O."""
    issues: list[GateIssue] = []

    for field, owner in (
        ("academic_owner", payload.academic_owner),
        ("accounts_owner", payload.accounts_owner),
    ):
        if not _present(owner.name):
            issues.append(_governance_issue("OWNER_NAME_REQUIRED", f"{field}.name", "Owner name is required"))
        if not _EMAIL.fullmatch(owner.email.strip()):
            issues.append(_governance_issue("OWNER_EMAIL_INVALID", f"{field}.email",
                                            "Valid owner email is required"))

    academic = payload.academic_owner.email.strip().lower()
    accounts = payload.accounts_owner.email.strip().lower()
    if academic == accounts and not payload.single_owner_attested:
        issues.append(
            _governance_issue("OWNERS_NOT_DISTINCT", "accounts_owner.email",
                              "Academic and Accounts owners must be distinct unless attested")
        )

    if not _present(payload.attested_by):
        issues.append(_governance_issue("ATTESTED_BY_REQUIRED", "attested_by",
                                        "Attesting authority is required"))
    if payload.attested_at is None or payload.attested_at.tzinfo is None \
            or payload.attested_at.utcoffset() is None:
        issues.append(_governance_issue("ATTESTED_AT_NAIVE", "attested_at",
                                        "Attestation timestamp must be timezone-aware"))

    return GateValidationResult(
        valid=not issues,
        issues=tuple(issues),
        has_pending_exceptions=False,
    )


def validate_all_gates(
    payload: OnboardingGatesPayload,
    *,
    archetype: str,
    state: str,
    today: date,
    mode: str = "new",
    prior_locked_sha256: str | None = None,
) -> GateValidationResult:
    """Aggregate all five gates deterministically, in gate order."""
    issues: list[GateIssue] = []

    if mode not in _ONBOARDING_MODES:
        issues.append(_all_issue("MODE_INVALID", "mode", f"Unknown onboarding mode {mode!r}"))
    elif mode != "new":
        if prior_locked_sha256 is None or not _SHA256.fullmatch(prior_locked_sha256):
            issues.append(
                _all_issue("PRIOR_LOCKED_SHA256_REQUIRED", "prior_locked_sha256",
                           "update/subscription mode requires a locked 64-char hex snapshot digest")
            )

    has_taxable_heads = any(firm.taxable for firm in payload.financial.firms)
    gstin_covered_by_firms = financial_gstin_coverage(payload.financial)
    legal = validate_legal_gate(
        payload.legal.model_copy(update={"gstin_covered_by_firms": gstin_covered_by_firms}),
        archetype=archetype,
        has_taxable_heads=has_taxable_heads,
        today=today,
    )
    compliance = validate_compliance_gate(payload.compliance, state=state)
    financial = validate_financial_gate(payload.financial)
    comms = validate_comms_gate(payload.comms)
    governance = validate_governance_gate(payload.governance)

    for result in (legal, compliance, financial, comms, governance):
        issues.extend(result.issues)

    return GateValidationResult(
        valid=not issues,
        issues=tuple(issues),
        has_pending_exceptions=legal.has_pending_exceptions,
    )
