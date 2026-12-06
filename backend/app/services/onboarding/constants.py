"""Immutable constants for the five-gate onboarding domain.

Pure data only: no DB, no network, no clock reads, no environment lookups.
Every collection is frozen (tuple / frozenset / MappingProxyType) or a
pre-compiled pattern so runtime code cannot mutate a rule after import.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final, Mapping

# ── Document series (Decision 38) ──────────────────────────────────────────
# Kept in exact sync with the live constants:
#   admission_service.APPLICATION_SERIES / ADMISSION_SERIES
#   fee_service.RECEIPT_SERIES
#   exit_service.CLEARANCE_SERIES
ONBOARDING_SERIES_KEYS: Final[tuple[str, str, str, str]] = (
    "application",
    "admission",
    "fee_receipt",
    "certificate",
)

# DocumentSeriesService defaults padding to 6 when a caller omits it; none of
# the four services above override it, so onboarding seeds this same value.
SERIES_PADDING: Final[Mapping[str, int]] = MappingProxyType(
    {key: 6 for key in ONBOARDING_SERIES_KEYS}
)

# ── Languages (Decision 31) ────────────────────────────────────────────────
ENGLISH_LANG_CODE: Final[str] = "en"

# 22 Eighth Schedule languages. Six have no ISO 639-1 code, so their
# ISO 639-2/3 codes are used: brx, doi, kok, mai, mni, sat.
EIGHTH_SCHEDULE_LANGUAGES: Final[tuple[str, ...]] = (
    "as",   # Assamese
    "bn",   # Bengali
    "brx",  # Bodo (ISO 639-3)
    "doi",  # Dogri (ISO 639-3)
    "gu",   # Gujarati
    "hi",   # Hindi
    "kn",   # Kannada
    "kok",  # Konkani (ISO 639-2/3)
    "ks",   # Kashmiri
    "mai",  # Maithili (ISO 639-3)
    "ml",   # Malayalam
    "mni",  # Manipuri (ISO 639-3)
    "mr",   # Marathi
    "ne",   # Nepali
    "or",   # Odia
    "pa",   # Punjabi
    "sa",   # Sanskrit
    "sat",  # Santali (ISO 639-3)
    "sd",   # Sindhi
    "ta",   # Tamil
    "te",   # Telugu
    "ur",   # Urdu
)

SUPPORTED_NOTICE_LANGUAGES: Final[tuple[str, ...]] = (
    ENGLISH_LANG_CODE,
    *EIGHTH_SCHEDULE_LANGUAGES,
)

# Primary state/UT language used to enforce "en + state language" at onboarding.
STATE_PRIMARY_LANGUAGES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "Andhra Pradesh": "te",
        "Arunachal Pradesh": "hi",
        "Assam": "as",
        "Bihar": "hi",
        "Chhattisgarh": "hi",
        "Goa": "kok",
        "Gujarat": "gu",
        "Haryana": "hi",
        "Himachal Pradesh": "hi",
        "Jharkhand": "hi",
        "Karnataka": "kn",
        "Kerala": "ml",
        "Madhya Pradesh": "hi",
        "Maharashtra": "mr",
        "Manipur": "mni",
        "Meghalaya": "en",
        "Mizoram": "en",
        "Nagaland": "en",
        "Odisha": "or",
        "Punjab": "pa",
        "Rajasthan": "hi",
        "Sikkim": "ne",
        "Tamil Nadu": "ta",
        "Telangana": "te",
        "Tripura": "bn",
        "Uttar Pradesh": "hi",
        "Uttarakhand": "hi",
        "West Bengal": "bn",
        "Delhi": "hi",
        "Jammu and Kashmir": "ks",
        "Ladakh": "ks",
        "Puducherry": "ta",
        "Chandigarh": "pa",
        "Andaman and Nicobar Islands": "en",
        "Dadra and Nagar Haveli and Daman and Diu": "gu",
        "Lakshadweep": "ml",
    }
)

# ── Statutory and identity (Decisions 21-29) ───────────────────────────────
PAN_REGEX: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
GSTIN_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
)

REGULATORY_BODIES: Final[frozenset[str]] = frozenset(
    {"aicte", "ugc", "pci", "bci", "nmc", "state_council"}
)

SIGNATORY_DESIGNATIONS: Final[tuple[str, ...]] = (
    "Principal",
    "Headmaster",
    "Director",
    "Registrar",
    "Controller of Examinations",
    "Chairman",
    "Managing Trustee",
    "Secretary",
    "Founder",
)
CUSTOM_SIGNATORY_DESIGNATION_ALLOWED: Final[bool] = True

ONBOARDING_CONTRACT_SUBTYPES: Final[frozenset[str]] = frozenset(
    {"msa", "order_form", "dpa", "consent_notice", "affiliation_proof"}
)
DOMAIN_MODES: Final[frozenset[str]] = frozenset(
    {"custom_domain", "platform_subdomain"}
)
EMAIL_MODES: Final[frozenset[str]] = frozenset(
    {"platform_default", "custom_smtp"}
)

# ── DPDP and retention (Decisions 35-36) ───────────────────────────────────
GRIEVANCE_MAX_SLA_DAYS: Final[int] = 90

RETENTION_BUCKETS: Final[tuple[int | str, ...]] = (1, 3, 5, 6, 8, 10, "permanent")
RETENTION_FLOORS: Final[Mapping[str, int | str]] = MappingProxyType(
    {
        "processing_logs": 1,
        "financial_tax": 6,
        "contracts": 8,
        "academic_tc": "permanent",
    }
)
RETENTION_DEFAULTS: Final[Mapping[str, int | str]] = MappingProxyType(
    {
        "processing_logs": 1,
        "financial_tax": 8,
        "contracts": 8,
        "academic_tc": "permanent",
    }
)

# ── Vault references and raw-secret rejection (Decisions 46-47) ────────────
VAULT_REF_PREFIXES: Final[tuple[str, ...]] = (
    "env://",
    "gcp-sm://",
    "aws-sm://",
    "vault://",
)
VAULT_REF_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^(?:env|gcp-sm|aws-sm|vault)://[A-Za-z0-9][A-Za-z0-9._/\-]*$"
)

RAW_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"rzp_live_[A-Za-z0-9]+"),
    re.compile(r"rzp_test_[A-Za-z0-9]+"),
    re.compile(r"sk_live_[A-Za-z0-9]+"),
    re.compile(r"sk_test_[A-Za-z0-9]+"),
    re.compile(r"pk_live_[A-Za-z0-9]+"),
    re.compile(r"EAAG[A-Za-z0-9_-]+"),
    re.compile(r"AIza[A-Za-z0-9_-]+"),
    re.compile(r"ghp_[A-Za-z0-9]+"),
    re.compile(r"xoxb-[A-Za-z0-9-]+"),
    re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
)
