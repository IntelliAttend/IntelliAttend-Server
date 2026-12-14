"""Adversarial tests for the pure five-gate constants module."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.onboarding import constants as c

BACKEND = Path(__file__).resolve().parents[2]


def _source(relative: str) -> str:
    return (BACKEND / relative).read_text(encoding="utf-8")


def _literal(path: str, name: str) -> str:
    match = re.search(rf'^{name}\s*=\s*"([^"]+)"', _source(path), re.MULTILINE)
    assert match, f"{name} not found in {path}"
    return match.group(1)


# ── purity ─────────────────────────────────────────────────────────────────
def test_module_has_no_db_network_or_clock_side_effects():
    src = _source("app/services/onboarding/constants.py")
    for forbidden in ("sqlalchemy", "httpx", "requests", "datetime", "os.environ", "get_session"):
        assert forbidden not in src


# ── document series ─────────────────────────────────────────────────────────
def test_series_keys_match_live_service_constants_exactly():
    live = (
        _literal("app/services/admission_service.py", "APPLICATION_SERIES"),
        _literal("app/services/admission_service.py", "ADMISSION_SERIES"),
        _literal("app/services/fee_service.py", "RECEIPT_SERIES"),
        _literal("app/services/exit_service.py", "CLEARANCE_SERIES"),
    )
    assert live == ("application", "admission", "fee_receipt", "certificate")
    assert tuple(c.ONBOARDING_SERIES_KEYS) == live
    assert "padding: int = 6" in _source("app/services/system/document_series_service.py")


def test_series_padding_is_fixed_and_total():
    assert set(c.SERIES_PADDING) == set(c.ONBOARDING_SERIES_KEYS)
    assert set(c.SERIES_PADDING.values()) == {6}


# ── languages ───────────────────────────────────────────────────────────────
def test_language_counts_and_codes():
    assert len(c.EIGHTH_SCHEDULE_LANGUAGES) == 22
    assert len(set(c.EIGHTH_SCHEDULE_LANGUAGES)) == 22
    assert len(c.SUPPORTED_NOTICE_LANGUAGES) == 23
    assert c.ENGLISH_LANG_CODE == "en"
    assert c.ENGLISH_LANG_CODE not in c.EIGHTH_SCHEDULE_LANGUAGES
    assert set(c.EIGHTH_SCHEDULE_LANGUAGES).issubset(c.SUPPORTED_NOTICE_LANGUAGES)
    for code in ("brx", "doi", "kok", "mai", "mni", "sat"):
        assert code in c.EIGHTH_SCHEDULE_LANGUAGES


def test_state_mapping_covers_all_indian_states_and_uts():
    expected = {
        "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
        "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
        "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya",
        "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim",
        "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand",
        "West Bengal", "Delhi", "Jammu and Kashmir", "Ladakh", "Puducherry",
        "Chandigarh", "Andaman and Nicobar Islands",
        "Dadra and Nagar Haveli and Daman and Diu", "Lakshadweep",
    }
    assert set(c.STATE_PRIMARY_LANGUAGES) == expected
    assert set(c.STATE_PRIMARY_LANGUAGES.values()) <= set(c.SUPPORTED_NOTICE_LANGUAGES)
    assert c.STATE_PRIMARY_LANGUAGES["Telangana"] == "te"
    assert c.STATE_PRIMARY_LANGUAGES["Andhra Pradesh"] == "te"
    assert c.STATE_PRIMARY_LANGUAGES["Karnataka"] == "kn"
    assert c.STATE_PRIMARY_LANGUAGES["Tamil Nadu"] == "ta"
    assert c.STATE_PRIMARY_LANGUAGES["Maharashtra"] == "mr"


# ── regexes ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value", ["ABCDE1234F", "ZZZZZ9999Z"])
def test_pan_accepts_valid(value: str):
    assert c.PAN_REGEX.fullmatch(value)


@pytest.mark.parametrize("value", ["abcde1234f", "ABCD1234F", "ABCDE123F", "ABCDE12345F", ""])
def test_pan_rejects_invalid(value: str):
    assert not c.PAN_REGEX.fullmatch(value)


@pytest.mark.parametrize("value", ["27AAPFU0939F1ZV", "36AABCT1234K1Z5"])
def test_gstin_accepts_valid(value: str):
    assert c.GSTIN_REGEX.fullmatch(value)


@pytest.mark.parametrize("value", ["27aapfu0939f1zv", "27AAPFU0939F1Z", "27AAPFU0939F1ZVV", ""])
def test_gstin_rejects_invalid(value: str):
    assert not c.GSTIN_REGEX.fullmatch(value)


@pytest.mark.parametrize("value", [
    "env://JWT_SECRET",
    "gcp-sm://projects/p/secrets/key/versions/1",
    "aws-sm://prod/app/api-key",
    "vault://secret/data/app/key",
])
def test_vault_ref_accepts_allowlisted_prefixes(value: str):
    assert c.VAULT_REF_REGEX.fullmatch(value)
    assert value.startswith(c.VAULT_REF_PREFIXES)


@pytest.mark.parametrize("value", [
    "rzp_live_abc123",
    "env://",
    "env://bad key",
    "https://example.com/key",
    "sk_live_abc123",
    "env://KEY?raw=abc",
])
def test_vault_ref_rejects_raw_secrets_and_malformed_paths(value: str):
    assert not c.VAULT_REF_REGEX.fullmatch(value)


@pytest.mark.parametrize("sample", [
    "rzp_live_abc123",
    "rzp_test_abc123",
    "sk_live_abc123",
    "sk_test_abc123",
    "pk_live_abc123",
    "EAAGabcdefgh",
    "AIzaSyBooFadQf3TZFvZOUJkihMUdgexrbeoQnE",
    "ghp_abcdef123",
    "xoxb-1234-5678",
    "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiIxIn0.abc123",
])
def test_every_raw_secret_pattern_fires(sample: str):
    assert any(pattern.search(sample) for pattern in c.RAW_SECRET_PATTERNS)


def test_raw_secret_patterns_do_not_match_vault_refs():
    for ref in ("env://JWT_SECRET", "vault://secret/data/app/key"):
        assert not any(pattern.search(ref) for pattern in c.RAW_SECRET_PATTERNS)


# ── statutory / DPDP constants ──────────────────────────────────────────────
def test_statutory_constants_are_locked():
    assert c.REGULATORY_BODIES == frozenset(
        {"aicte", "ugc", "pci", "bci", "nmc", "state_council"}
    )
    assert len(c.SIGNATORY_DESIGNATIONS) == 9
    assert "Controller of Examinations" in c.SIGNATORY_DESIGNATIONS
    assert c.CUSTOM_SIGNATORY_DESIGNATION_ALLOWED is True
    assert c.ONBOARDING_CONTRACT_SUBTYPES == frozenset(
        {"msa", "order_form", "dpa", "consent_notice", "affiliation_proof"}
    )
    assert c.DOMAIN_MODES == frozenset({"custom_domain", "platform_subdomain"})
    assert c.EMAIL_MODES == frozenset({"platform_default", "custom_smtp"})


def test_dpdp_retention_constants_are_locked():
    assert c.GRIEVANCE_MAX_SLA_DAYS == 90
    assert c.RETENTION_BUCKETS == (1, 3, 5, 6, 8, 10, "permanent")
    assert c.RETENTION_FLOORS["processing_logs"] == 1
    assert c.RETENTION_FLOORS["financial_tax"] == 6
    assert c.RETENTION_FLOORS["contracts"] == 8
    assert c.RETENTION_FLOORS["academic_tc"] == "permanent"
    assert c.RETENTION_DEFAULTS["financial_tax"] == 8


# ── runtime immutability ────────────────────────────────────────────────────
def test_runtime_mutation_is_refused():
    with pytest.raises(TypeError):
        c.STATE_PRIMARY_LANGUAGES["Telangana"] = "hi"  # type: ignore[index]
    with pytest.raises(TypeError):
        c.RETENTION_FLOORS["processing_logs"] = 99  # type: ignore[index]
    with pytest.raises(TypeError):
        c.SERIES_PADDING["application"] = 4  # type: ignore[index]
    with pytest.raises(TypeError):
        c.ONBOARDING_SERIES_KEYS[0] = "x"  # type: ignore[index]
