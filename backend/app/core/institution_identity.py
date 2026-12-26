"""Identity agreement rules for institution type, archetype and stage bands.

There are three ways to write identity today: the super-admin profile endpoint,
the setup-draft publish, and the tenant typed-settings endpoint. Without one
shared rule they can disagree — a college can carry a school archetype and a
school can be offered Lateral Entry. This module is that single rule.

An archetype is a **seed preset** (terminology, defaults, starter org), never
a code path. Institution type is identity metadata. They must agree. Stage
bands say which part of the education ladder this institution actually serves:
a pre-primary-only school, a 6–10 school, an 11–12 senior-secondary school and
a composite K–12 school are all different institutions even though all four
are "k12".
"""

from __future__ import annotations

from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import resolve_setting

ARCHETYPE_TO_TYPE: Final[dict[str, str]] = {
    "k12_school": "k12",
    "engineering_college": "college",
    "university": "university",
    "coaching_center": "coaching",
}
TYPE_TO_ARCHETYPE: Final[dict[str, str]] = {v: k for k, v in ARCHETYPE_TO_TYPE.items()}

#: UDISE+ Data Capture Format school-category codes (2025-26), expressed as
#: the exact class ranges the institution actually serves. A school is not
#: one thing: pre-primary-only, 6–10, 11–12 and composite K–12 are distinct
#: statutory categories with different infrastructure and student data.
SCHOOL_STAGE_BANDS: Final[tuple[str, ...]] = (
    "pre_primary_only",          # code 12 — pre-primary only
    "primary_1_5",               # code 1  — classes 1–5
    "upper_primary_1_8",         # code 2  — classes 1–8
    "upper_primary_6_8",         # code 4  — classes 6–8
    "secondary_1_10",            # code 6  — classes 1–10
    "secondary_6_10",            # code 7  — classes 6–10
    "secondary_9_10",            # code 8  — classes 9–10
    "higher_secondary_1_12",     # code 3  — classes 1–12 (composite K–12)
    "higher_secondary_6_12",     # code 5  — classes 6–12
    "higher_secondary_9_12",     # code 10 — classes 9–12
    "senior_secondary_11_12",    # code 11 — classes 11–12 / junior college
)
#: AISHE levels of programmes (Certificate → PhD) plus the university-with-
#: affiliated-colleges structural variant. "Institution" is a generic word —
#: the product distinguishes University, affiliated/standalone College and
#: school by the data collected, not by a single flag.
HIGHER_ED_BANDS: Final[tuple[str, ...]] = (
    "certificate", "diploma", "pg_diploma", "undergraduate", "postgraduate",
    "integrated", "phd", "university_with_colleges",
)
COACHING_BANDS: Final[tuple[str, ...]] = (
    "school_coaching", "competitive_exam", "professional_certification", "skill_training",
)
#: Earlier aliases accepted and canonicalised so no saved tenant data breaks.
LEGACY_BAND_ALIASES: Final[dict[str, str]] = {
    "pre_primary": "pre_primary_only",
    "primary": "primary_1_5",
    "middle": "upper_primary_6_8",
    "secondary": "secondary_9_10",
    "senior_secondary": "senior_secondary_11_12",
    "composite_k12": "higher_secondary_1_12",
}
ALL_BANDS: Final[frozenset[str]] = frozenset(
    (*SCHOOL_STAGE_BANDS, *HIGHER_ED_BANDS, *COACHING_BANDS)
)
BANDS_FOR_TYPE: Final[dict[str, frozenset[str]]] = {
    "k12": frozenset(SCHOOL_STAGE_BANDS),
    "college": frozenset(HIGHER_ED_BANDS),
    "university": frozenset(HIGHER_ED_BANDS),
    "coaching": frozenset(COACHING_BANDS),
}

#: Sub-type within the provisioned type — the institution selects this itself.
#: Engineering (AICTE), general degree (UGC), professional (PCI/BCI/NMC) and
#: standalone diploma are different institutions with different statutory
#: bodies and fee/GST treatment (recognised qualification vs commercial coaching).
SUBTYPES_FOR_TYPE: Final[dict[str, tuple[str, ...]]] = {
    "k12": ("government", "aided", "private", "private_unaided"),
    "college": (
        "engineering", "general_degree", "professional", "polytechnic",
        "standalone_diploma", "constituent_college", "affiliated_college",
    ),
    "university": ("central", "state", "deemed", "university_private"),
    "coaching": ("school_subject", "competitive_exam", "professional_exam", "skill_training"),
}
ALL_SUBTYPES: Final[frozenset[str]] = frozenset(
    s for values in SUBTYPES_FOR_TYPE.values() for s in values
)


class IdentityMismatchError(ValueError):
    """Identity facts disagree; refuse the write rather than silently pick one."""


def canonical_band(key: str) -> str:
    """Accept legacy aliases but always store the statutory category code."""
    return LEGACY_BAND_ALIASES.get(key, key)


def validate_bands(institution_type: str, bands: list[str]) -> list[str]:
    """Validate stage bands against institution type; no silent repairs."""
    if not isinstance(bands, (list, tuple)):
        raise IdentityMismatchError("institution_bands must be a list")
    cleaned: list[str] = []
    allowed = BANDS_FOR_TYPE.get(institution_type)
    if allowed is None:
        raise IdentityMismatchError(f"Unknown institution type {institution_type!r}")
    for band in bands:
        if not isinstance(band, str) or not band.strip():
            raise IdentityMismatchError("institution_bands entries must be non-empty strings")
        key = canonical_band(band.strip())
        if key not in ALL_BANDS:
            raise IdentityMismatchError(f"Unknown institution band {key!r}")
        if key not in allowed:
            raise IdentityMismatchError(
                f"Band {key!r} is not valid for a {institution_type} institution"
            )
        if key not in cleaned:
            cleaned.append(key)
    return cleaned


def validate_subtype(institution_type: str, subtype: str | None) -> str | None:
    """Validate a self-selected institution sub-type against its type."""
    if subtype is None or subtype == "":
        return None
    allowed = SUBTYPES_FOR_TYPE.get(institution_type)
    if allowed is None:
        raise IdentityMismatchError(f"Unknown institution type {institution_type!r}")
    if subtype not in allowed:
        raise IdentityMismatchError(
            f"Sub-type {subtype!r} is not valid for a {institution_type} institution"
        )
    return subtype


def validate_type_archetype(institution_type: str, archetype: str) -> None:
    """Refuse a type/archetype pair that would render the wrong vocabulary."""
    expected = ARCHETYPE_TO_TYPE.get(archetype)
    if expected is None:
        raise IdentityMismatchError(f"Unknown archetype {archetype!r}")
    if institution_type != expected:
        raise IdentityMismatchError(
            f"Institution type {institution_type!r} does not match archetype "
            f"{archetype!r} (expected {expected!r})"
        )


async def assert_bands_for(
    session: AsyncSession, institution_id: str, bands: list[str]
) -> None:
    """Validate stage bands against the provisioned institution type only.

    Bands are institution-owned data. A pre-existing type/archetype drift
    must not block a tenant from saving its own bands — that drift is a
    platform-level repair, handled separately.
    """
    from app.models.institution import Institution

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise IdentityMismatchError(f"Institution {institution_id!r} not found")
    validate_bands(str(inst.institution_type), bands)


async def assert_identity_agreement(
    session: AsyncSession,
    institution_id: str,
    *,
    institution_type: str | None = None,
    archetype: str | None = None,
    bands: list[str] | None = None,
) -> None:
    """Check a proposed identity change against the current stored truth.

    Used by every write path (platform profile, lifecycle archetype, typed
    settings) so the pair can never drift after publish.
    """
    from app.models.institution import Institution

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise IdentityMismatchError(f"Institution {institution_id!r} not found")
    current_type = institution_type or inst.institution_type
    current_archetype = archetype or await resolve_setting(
        session, "tenant_archetype", institution_id=institution_id
    )
    # An institution that has not chosen an archetype yet is allowed; the
    # readiness gate blocks activation, and no other type's options render.
    if current_archetype:
        validate_type_archetype(str(current_type), str(current_archetype))
    if bands is not None:
        validate_bands(str(current_type), bands)


def progression_rule_for(archetype: str) -> str:
    """Annual-grade for schools/coaching, credit-based for higher education."""
    return "credit_based" if archetype in ("engineering_college", "university") else "annual_grade"
