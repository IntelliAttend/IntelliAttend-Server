"""Pure onboarding domain constants, gate validation and canonical hashing.

Nothing in this package performs DB, network or clock I/O at import time.
"""

from app.services.onboarding.canonical_hash import (
    canonical_onboarding_json,
    canonical_onboarding_payload,
    compute_onboarding_payload_sha256,
)
from app.services.onboarding.gate_validator import (
    GateIssue,
    GateValidationResult,
    OnboardingGatesPayload,
    validate_all_gates,
    validate_comms_gate,
    validate_compliance_gate,
    validate_financial_gate,
    validate_governance_gate,
    validate_legal_gate,
)

__all__ = [
    "GateIssue",
    "GateValidationResult",
    "OnboardingGatesPayload",
    "canonical_onboarding_json",
    "canonical_onboarding_payload",
    "compute_onboarding_payload_sha256",
    "validate_all_gates",
    "validate_comms_gate",
    "validate_compliance_gate",
    "validate_financial_gate",
    "validate_governance_gate",
    "validate_legal_gate",
]
