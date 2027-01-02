"""Typed, scoped, validated institution settings.

Every tenant-specific value lives here. Nothing is a hardcoded constant in a
module.

A setting has four things:

  key         the stable name, e.g. "fiscal_year_start_month"
  value_type  the type it holds - anything else is refused
  default     what a tenant gets if it never sets one
  validator   an optional function that refuses bad values

Resolution walks the scope chain from most specific to least specific:

    section -> program -> department -> campus -> institution -> default

so a campus can run six periods while another runs eight, and a section can
override that further, without a code branch anywhere.

Usage
-----
    from app.core.settings import get_setting, set_setting

    month = get_setting("fiscal_year_start_month")          # institution row or platform default 7
    month = get_setting("fiscal_year_start_month", scope_type="campus", scope_id="c1")

    set_setting("fiscal_year_start_month", 7, scope_type="campus",
                scope_id="c1", actor_id="u-1")

Writing a key that is not registered raises. Writing a value that fails its
validator raises. There is no free-form escape hatch - that is the point.
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_FISCAL_START_MONTH
from app.core.database import get_session_factory
from app.core.tenancy.capabilities import TEMPLATES
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.tenant_lifecycle import ARCHETYPES
from app.models.institution_setting import InstitutionSetting

logger = logging.getLogger(__name__)


class SettingType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    STRING_LIST = "string_list"
    #: A bounded, JSON-serialisable object or array. Used for structured exam
    #: preferences (field schemas, reusable design blocks) that do not justify
    #: their own table. The 256 KB ceiling keeps this from becoming a blob store.
    JSON = "json"


class SettingError(Exception):
    """Base class for setting failures."""


class UnknownSettingError(SettingError):
    """The key is not in the registry."""


class InvalidSettingValueError(SettingError):
    """The value does not match the declared type or failed its validator."""


class SettingScope(StrEnum):
    """The scope chain, most specific first."""

    SECTION = "section"
    PROGRAM = "program"
    DEPARTMENT = "department"
    CAMPUS = "campus"
    INSTITUTION = "institution"


# The chain the resolver walks, most specific first.
SCOPE_ORDER: tuple[SettingScope, ...] = (
    SettingScope.SECTION,
    SettingScope.PROGRAM,
    SettingScope.DEPARTMENT,
    SettingScope.CAMPUS,
    SettingScope.INSTITUTION,
)


@dataclass(frozen=True)
class SettingSpec:
    """One registered setting."""

    key: str
    value_type: SettingType
    default: Any
    description: str
    validator: Callable[[Any], Any] | None = None
    # When no institution_settings row exists, read the value from this column
    # on the institutions row. Keeps one source of truth for facts that are
    # both identity and policy (TODO A1).
    institution_column: str | None = None


# ── validators ────────────────────────────────────────────────────────
def _validate_month(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidSettingValueError("fiscal_year_start_month must be an integer month")
    if not 1 <= value <= 12:
        raise InvalidSettingValueError("fiscal_year_start_month must be between 1 and 12")
    return value


def _validate_non_empty(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidSettingValueError("value must be a non-empty string")
    return value.strip()


def _validate_logo_path(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 300:
        raise InvalidSettingValueError("logo storage path must be a string of 300 characters or fewer")
    return value.strip()


def _validate_prefix(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidSettingValueError("value must be a string")
    cleaned = value.strip().upper()
    if not cleaned:
        raise InvalidSettingValueError("prefix must not be empty")
    if len(cleaned) > 20:
        raise InvalidSettingValueError("prefix must be 20 characters or fewer")
    if not cleaned.isalnum():
        raise InvalidSettingValueError("prefix may contain only letters and digits")
    return cleaned


def _validate_domain(value: Any) -> str:
    if not isinstance(value, str) or "@" in value:
        raise InvalidSettingValueError("domain must be a bare hostname, e.g. school.edu")
    cleaned = value.strip().lower().lstrip("@")
    if not cleaned:
        raise InvalidSettingValueError("domain must not be empty")
    if "." not in cleaned:
        raise InvalidSettingValueError("domain must contain a dot, e.g. school.edu")
    return cleaned


def _validate_retention_days(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidSettingValueError("tenant_exit_retention_days must be an integer")
    if not 0 <= value <= 3650:
        raise InvalidSettingValueError(
            "tenant_exit_retention_days must be between 0 and 3650 days"
        )
    return value


#: The two examination systems the designer adapts to. Empty means "derive it
#: from the institution archetype" rather than "no audience".
EXAM_AUDIENCES = ("school", "college")

#: Level vocabulary shared with the question-type registry. Empty means "all".
EXAM_LEVELS = (
    "preprimary",
    "primary",
    "middle",
    "secondary",
    "senior",
    "undergrad",
    "engineering",
    "postgrad",
    "professional",
)

#: A hard ceiling on structured settings. Beyond this a dedicated table is the
#: honest answer, not a bigger JSON blob.
_MAX_JSON_BYTES = 256 * 1024


def _validate_audience(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidSettingValueError("exam.default_audience must be a string")
    if value not in ("", *EXAM_AUDIENCES):
        raise InvalidSettingValueError(
            f"exam.default_audience must be empty or one of {list(EXAM_AUDIENCES)}"
        )
    return value


def _validate_level(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidSettingValueError("exam.default_level must be a string")
    if value not in ("", *EXAM_LEVELS):
        raise InvalidSettingValueError(
            f"exam.default_level must be empty or one of {list(EXAM_LEVELS)}"
        )
    return value


def _validate_hidden_types(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise InvalidSettingValueError("exam.hidden_question_types must be a list")
    seen: set[str] = set()
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise InvalidSettingValueError(
                "exam.hidden_question_types entries must be strings"
            )
        if not 1 <= len(item) <= 40 or not item.replace("_", "").isalnum():
            raise InvalidSettingValueError(
                "exam.hidden_question_types entries must be slug-like ids"
            )
        if item not in seen:
            seen.add(item)
            out.append(item)
    if len(out) > 200:
        raise InvalidSettingValueError(
            "exam.hidden_question_types is limited to 200 entries"
        )
    return out


def _validate_field_schema(value: Any) -> dict[str, Any]:
    """Structural validation only; labels and visibility are tenant choices.

    Unknown audiences and unknown field attributes are preserved so a newer
    client can add options without an older server rewriting them away.
    """
    if not isinstance(value, dict):
        raise InvalidSettingValueError("exam.field_schema must be an object")
    if len(value) > 20:
        raise InvalidSettingValueError("exam.field_schema has too many audiences")
    for audience, fields in value.items():
        if not isinstance(audience, str) or not 1 <= len(audience) <= 40:
            raise InvalidSettingValueError(
                "exam.field_schema keys must be audience names"
            )
        if not isinstance(fields, dict):
            raise InvalidSettingValueError(
                f"exam.field_schema[{audience!r}] must be an object"
            )
        if len(fields) > 100:
            raise InvalidSettingValueError(
                f"exam.field_schema[{audience!r}] has too many fields"
            )
        for field_name, spec in fields.items():
            if not isinstance(field_name, str) or not 1 <= len(field_name) <= 40:
                raise InvalidSettingValueError(
                    "exam.field_schema field names must be short strings"
                )
            if not isinstance(spec, dict):
                raise InvalidSettingValueError(
                    f"exam.field_schema[{audience!r}][{field_name!r}] must be an object"
                )
            label = spec.get("label")
            if label is not None and (
                not isinstance(label, str) or len(label) > 80
            ):
                raise InvalidSettingValueError(
                    f"exam.field_schema[{audience!r}][{field_name!r}].label "
                    "must be a string of at most 80 characters"
                )
            for flag in ("visible", "required"):
                if flag in spec and not isinstance(spec[flag], bool):
                    raise InvalidSettingValueError(
                        f"exam.field_schema[{audience!r}][{field_name!r}].{flag} "
                        "must be a boolean"
                    )
    return value


def _validate_design_blocks(value: Any) -> dict[str, Any]:
    """Institution-level reusable design blocks.

    A block is inert JSON: a name, a category and a design partial. It is never
    executed, and its size is capped by the JSON setting ceiling.
    """
    if not isinstance(value, dict):
        raise InvalidSettingValueError("exam.design_blocks must be an object")
    blocks = value.get("blocks")
    if blocks is None:
        blocks = {}
    if not isinstance(blocks, dict):
        raise InvalidSettingValueError("exam.design_blocks.blocks must be an object")
    if len(blocks) > 100:
        raise InvalidSettingValueError(
            "exam.design_blocks is limited to 100 blocks"
        )
    for block_id, block in blocks.items():
        if not isinstance(block_id, str) or not 1 <= len(block_id) <= 64:
            raise InvalidSettingValueError(
                "exam.design_blocks block ids must be short strings"
            )
        if not isinstance(block, dict):
            raise InvalidSettingValueError(
                f"exam.design_blocks[{block_id!r}] must be an object"
            )
        name = block.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 80:
            raise InvalidSettingValueError(
                f"exam.design_blocks[{block_id!r}].name must be 1-80 characters"
            )
        category = block.get("category")
        if category is not None and (
            not isinstance(category, str) or len(category) > 40
        ):
            raise InvalidSettingValueError(
                f"exam.design_blocks[{block_id!r}].category must be a short string"
            )
        payload = block.get("payload")
        if not isinstance(payload, dict):
            raise InvalidSettingValueError(
                f"exam.design_blocks[{block_id!r}].payload must be an object"
            )
    version = value.get("version", 1)
    try:
        version_no = int(version)
    except (TypeError, ValueError) as exc:
        raise InvalidSettingValueError(
            "exam.design_blocks.version must be an integer"
        ) from exc
    return {"version": version_no, "blocks": blocks}


#: Standard admission types every institution may adopt in setup. The
#: institution enables the subset it actually offers (see
#: ARCHETYPE_ADMISSION_TYPES for the seed per archetype); the admission
#: form then offers only the enabled subset.
STANDARD_ADMISSION_TYPES: tuple[str, ...] = (
    "Regular",
    "Lateral Entry",
    "Transfer / Migration",
    "Re-admission",
    "Spot Admission",
)

#: Seed enabled-list per tenant archetype, applied only until the
#: institution saves its own `admission_types` override in setup.
ARCHETYPE_ADMISSION_TYPES: dict[str, list[str]] = {
    "k12_school": ["Regular", "Transfer / Migration", "Re-admission"],
    "engineering_college": [
        "Regular", "Lateral Entry", "Transfer / Migration", "Re-admission",
    ],
    "university": [
        "Regular", "Lateral Entry", "Transfer / Migration", "Re-admission",
    ],
    "coaching_center": ["Regular", "Re-admission"],
}


#: Admission quota / category basis is a separate dimension from admission
#: type (how they enter) and service (what they pay for). Defaults seeded by
#: archetype; an empty saved list disables the field entirely.
STANDARD_ADMISSION_QUOTAS: tuple[str, ...] = (
    "General", "OBC", "SC", "ST", "EWS",
    "Convenor / Category A", "Management / Category B",
    "NRI / NRI Sponsored", "Foreign / OCI / CIWG",
)
ARCHETYPE_ADMISSION_QUOTAS: dict[str, list[str]] = {
    "k12_school": ["General", "OBC", "SC", "ST", "EWS"],
    "engineering_college": [
        "General", "OBC", "SC", "ST", "EWS",
        "Convenor / Category A", "Management / Category B",
        "NRI / NRI Sponsored", "Foreign / OCI / CIWG",
    ],
    "university": [
        "General", "OBC", "SC", "ST", "EWS",
        "Convenor / Category A", "Management / Category B",
        "NRI / NRI Sponsored", "Foreign / OCI / CIWG",
    ],
    "coaching_center": ["General"],
}


def _validate_admission_quotas(value: Any) -> list[str]:
    """Enabled quota labels. Empty list means the institution does not track it."""
    if not isinstance(value, (list, tuple)):
        raise InvalidSettingValueError("admission_quotas must be a list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidSettingValueError("admission_quotas entries must be non-empty strings")
        name = item.strip()
        if len(name) > 30:
            raise InvalidSettingValueError("admission_quotas entries must be 30 characters or fewer")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _validate_infrastructure_blocks(value: Any) -> list[str]:
    """Names of the institution's own blocks/buildings/hostels/wings.

    Institutional local data — the tenant records it once and owns it.
    Counts of campuses/departments/courses stay authoritative in their
    own tables; this list is only for the physical/organisational blocks
    the institution wants to name for its own use.
    """
    if not isinstance(value, (list, tuple)):
        raise InvalidSettingValueError("infrastructure_blocks must be a list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidSettingValueError("infrastructure_blocks entries must be non-empty strings")
        name = item.strip()
        if len(name) > 60:
            raise InvalidSettingValueError("infrastructure_blocks entries must be 60 characters or fewer")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


#: Class levels / years of study are the institution's own vocabulary. They
#: are NOT intake batches: a school runs Class 10 or Inter I, a college runs
#: 1st–4th year, a coaching centre runs its own stages. The timetable, sections
#: and class displays use these labels; batch year stays an admission cohort.
ARCHETYPE_CLASS_LEVELS: dict[str, list[str]] = {
    "k12_school": [
        "Pre-primary", "Class 1", "Class 2", "Class 3", "Class 4", "Class 5",
        "Class 6", "Class 7", "Class 8", "Class 9", "Class 10",
        "Inter I", "Inter II",
    ],
    "engineering_college": ["1st Year", "2nd Year", "3rd Year", "4th Year"],
    "university": ["1st Year", "2nd Year", "3rd Year", "4th Year", "PG"],
    "coaching_center": ["Foundation", "Intermediate", "Advanced"],
}


def _validate_class_levels(value: Any) -> list[str]:
    """Ordered, labelled class levels chosen by the institution itself."""
    if not isinstance(value, (list, tuple)):
        raise InvalidSettingValueError("class_levels must be a list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidSettingValueError("class_levels entries must be non-empty strings")
        label = item.strip()
        if len(label) > 60:
            raise InvalidSettingValueError("class_levels entries must be 60 characters or fewer")
        if label not in cleaned:
            cleaned.append(label)
    return cleaned


def _validate_progression_rule(value: Any) -> str:
    if value not in ("annual_grade", "credit_based"):
        raise InvalidSettingValueError("progression_rule must be annual_grade or credit_based")
    return str(value)


def _validate_institution_bands(value: Any) -> list[str]:
    """Stage bands an institution actually serves (pre-primary, 6–10, 11–12…).

    The type/band agreement check needs a DB read and lives in
    core.institution_identity (called by every write path). This validator
    only enforces the vocabulary and shape.
    """
    from app.core.institution_identity import ALL_BANDS, canonical_band

    if not isinstance(value, (list, tuple)):
        raise InvalidSettingValueError("institution_bands must be a list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidSettingValueError("institution_bands entries must be non-empty strings")
        key = canonical_band(item.strip())
        if key not in ALL_BANDS:
            raise InvalidSettingValueError(f"Unknown institution band {key!r}")
        if key not in cleaned:
            cleaned.append(key)
    return cleaned


def _validate_institution_subtype(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidSettingValueError("institution_subtype must be a non-empty string")
    from app.core.institution_identity import ALL_SUBTYPES

    key = value.strip()
    if key not in ALL_SUBTYPES:
        raise InvalidSettingValueError(f"Unknown institution subtype {key!r}")
    return key


def _validate_admission_types(value: Any) -> list[str]:
    """Enabled admission types (how a student enters: Regular, Lateral...).

    At least one type must stay enabled and "Regular" (first-time entry)
    is always offered — an institution that offers nothing else still
    admits new students. Names are capped at 30 chars to fit labels like
    "Transfer / Migration" on the admission form.
    """
    if not isinstance(value, (list, tuple)) or not value:
        raise InvalidSettingValueError("admission_types must be a non-empty list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidSettingValueError("admission_types entries must be non-empty strings")
        name = item.strip()
        if len(name) > 30:
            raise InvalidSettingValueError("admission_types entries must be 30 characters or fewer")
        if name not in cleaned:
            cleaned.append(name)
    if "Regular" not in cleaned:
        raise InvalidSettingValueError("admission_types must include 'Regular'")
    return cleaned


ADMISSION_EDIT_LOCK_AREAS: tuple[str, ...] = (
    "admission_number",
    "roll_number",
    "admission_dates",
    "student_contact",
    "course_placement",
    "hostel_transport",
    "guardians",
    "addresses",
    "additional_info",
    "medical",
    "siblings",
    "office_use",
    "documents",
    "family_photos",
    "notes",
    "fee_record",
)


def _validate_admission_edit_locks(value: Any) -> dict[str, bool]:
    if not isinstance(value, dict):
        raise InvalidSettingValueError("admission_edit_locks must be an object")
    unknown = set(value) - set(ADMISSION_EDIT_LOCK_AREAS)
    if unknown:
        raise InvalidSettingValueError(
            f"Unknown admission edit lock areas: {', '.join(sorted(unknown))}"
        )
    out: dict[str, bool] = {}
    for key, locked in value.items():
        if not isinstance(locked, bool):
            raise InvalidSettingValueError(f"admission_edit_locks.{key} must be a boolean")
        out[key] = locked
    return out


def _validate_admission_services(value: Any) -> list[str]:
    """Enabled admission categories/services (e.g. DayScholar, Residential).

    At least one service must stay enabled — an admission always has a
    category. Names are capped at 20 chars to fit admissions.category.
    """
    if not isinstance(value, (list, tuple)) or not value:
        raise InvalidSettingValueError("admission_services must be a non-empty list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidSettingValueError("admission_services entries must be non-empty strings")
        name = item.strip()
        if len(name) > 20:
            raise InvalidSettingValueError("admission_services entries must be 20 characters or fewer")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


# ── the registry ──────────────────────────────────────────────────────
# Every key the platform knows. A key not listed here cannot be stored.
REGISTRY: dict[str, SettingSpec] = {
    spec.key: spec
    for spec in (
        SettingSpec(
            key="fiscal_year_start_month",
            value_type=SettingType.INTEGER,
            default=DEFAULT_FISCAL_START_MONTH,
            description=(
                "Month the fiscal/academic year turns over. The platform "
                "default is July. A tenant's institutions.fiscal_year_start_month "
                "is authoritative when no scoped override row exists."
            ),
            validator=_validate_month,
            institution_column="fiscal_year_start_month",
        ),
        SettingSpec(
            key="admission_number_prefix",
            value_type=SettingType.STRING,
            default="ADM",
            description="Prefix on admission numbers.",
            validator=_validate_prefix,
        ),
        SettingSpec(
            key="late_fee_rule",
            value_type=SettingType.STRING,
            default="",
            description="Institution late-fee policy text (e.g. '1% per month after due date').",
        ),
        SettingSpec(
            key="concession_ceiling",
            value_type=SettingType.INTEGER,
            default=0,
            description="Maximum concession amount (INR) an admission officer may grant without approval.",
        ),
        SettingSpec(
            key="refund_policy",
            value_type=SettingType.STRING,
            default="",
            description="Institution refund policy text.",
        ),
        SettingSpec(
            key="application_number_prefix",
            value_type=SettingType.STRING,
            default="APP",
            description="Prefix on enquiry/application numbers.",
            validator=_validate_prefix,
        ),
        SettingSpec(
            key="guardian_phone_otp_required",
            value_type=SettingType.BOOLEAN,
            default=False,
            description=(
                "When true, an admission cannot be approved until the guardian "
                "phone on the admission has been verified by WhatsApp OTP. "
                "Off by default so institutions that do not use WhatsApp are "
                "unaffected; turn it on in Institution Setup once the OpenWA "
                "gateway session is paired."
            ),
        ),
        SettingSpec(
            key="receipt_number_prefix",
            value_type=SettingType.STRING,
            default="RCPT",
            description="Prefix on fee receipt numbers.",
            validator=_validate_prefix,
        ),
        SettingSpec(
            key="certificate_number_prefix",
            value_type=SettingType.STRING,
            default="CERT",
            description="Prefix on certificate numbers, including transfer certificates.",
            validator=_validate_prefix,
        ),
        SettingSpec(
            key="student_email_domain",
            value_type=SettingType.STRING,
            default="",
            description=(
                "Domain for generated student login addresses. Empty means "
                "derive it from the institution's own domain."
            ),
            validator=_validate_domain,
        ),
        SettingSpec(
            key="academic_year_label",
            value_type=SettingType.STRING,
            default="",
            description=(
                "Label of the current academic year, e.g. 2026-27. Empty "
                "means compute it from the fiscal year start month."
            ),
            validator=_validate_non_empty,
        ),
        SettingSpec(
            key="numbering_scope",
            value_type=SettingType.STRING,
            default="campus",
            description=(
                "What a document series is scoped by: 'institution' or "
                "'campus'. A campus running its own receipt series sets "
                "'campus'."
            ),
            validator=lambda v: v if v in ("institution", "campus") else _validate_non_empty(v),
        ),
        SettingSpec(
            key="tenant_archetype",
            value_type=SettingType.STRING,
            default="",
            description=(
                "The archetype preset this tenant runs: 'k12_school', "
                "'engineering_college', 'university' or 'coaching_center'. "
                "Empty means not chosen yet, and the readiness gate will not "
                "let the tenant go live until it is. An archetype is a seed "
                "preset - default hierarchy, grids, policies - never a code "
                "path (INSTITUTION_MODEL.md §10)."
            ),
            validator=lambda v: v if v in ("", *ARCHETYPES) else _validate_non_empty(v),
        ),
        *[
            SettingSpec(
                key=f"label_{name}",
                value_type=SettingType.STRING,
                default="",
                description=(
                    f"Optional tenant override for the {name} label. Empty means "
                    "use the archetype preset; it is a label only, never logic."
                ),
                validator=lambda v: v if isinstance(v, str) else _validate_non_empty(v),
            )
            for name in ("department", "program", "section", "term", "class")
        ],
        SettingSpec(
            key="working_days",
            value_type=SettingType.STRING_LIST,
            default=["mon", "tue", "wed", "thu", "fri"],
            description="Working weekdays for this tenant, used by the calendar resolver.",
            validator=lambda v: v if isinstance(v, list) and all(
                str(x).lower() in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
                for x in v
            ) else _validate_non_empty(v),
        ),
        SettingSpec(
            key="capability_template",
            value_type=SettingType.STRING,
            default="departmental",
            description=(
                "Authority preset for this tenant: 'solo_operator', "
                "'departmental' or 'committee'. Seed preset only — explicit "
                "role_capabilities rows still win over it."
            ),
            validator=lambda v: v if v in TEMPLATES else _validate_non_empty(v),
        ),
        SettingSpec(
            key="tenant_exit_retention_days",
            value_type=SettingType.INTEGER,
            default=90,
            description=(
                "How many days a tenant's data is retained after the tenant "
                "is archived. The retention period is a promise to the "
                "school, so it is a setting and not a constant. Zero means "
                "the data may be purged as soon as the exit is approved."
            ),
            validator=_validate_retention_days,
        ),
        SettingSpec(
            key="exam.default_audience",
            value_type=SettingType.STRING,
            default="",
            description=(
                "Institution default for the examination system: 'school', "
                "'college' or empty. Empty lets the institution archetype "
                "decide. Every examination may still override it."
            ),
            validator=_validate_audience,
        ),
        SettingSpec(
            key="exam.default_level",
            value_type=SettingType.STRING,
            default="",
            description=(
                "Default education level for the question palette and template "
                "library. Empty means 'show all levels'."
            ),
            validator=_validate_level,
        ),
        SettingSpec(
            key="exam.field_schema",
            value_type=SettingType.JSON,
            default={},
            description=(
                "Per-audience overrides for examination setup fields: label, "
                "visibility and required. Merged over the built-in preset; "
                "hidden fields are neither rendered nor validated."
            ),
            validator=_validate_field_schema,
        ),
        SettingSpec(
            key="exam.design_blocks",
            value_type=SettingType.JSON,
            default={"version": 1, "blocks": {}},
            description=(
                "Institution-level reusable design blocks (named canvas/header "
                "fragments). Inert JSON, capped at 100 blocks and 256 KB."
            ),
            validator=_validate_design_blocks,
        ),
        SettingSpec(
            key="exam.hidden_question_types",
            value_type=SettingType.STRING_LIST,
            default=[],
            description=(
                "Question-type ids hidden from this institution's palette. "
                "Hiding never deletes authored questions."
            ),
            validator=_validate_hidden_types,
        ),
        SettingSpec(
            key="progression_rule",
            value_type=SettingType.STRING,
            default="annual_grade",
            description=(
                "How students move between years: annual_grade for schools "
                "and coaching centres, credit_based for colleges/universities. "
                "The institutions.progression_rule column is authoritative "
                "until this scoped setting overrides it."
            ),
            validator=_validate_progression_rule,
            institution_column="progression_rule",
        ),
        SettingSpec(
            key="institution_subtype",
            value_type=SettingType.STRING,
            default="",
            description=(
                "Institution's own sub-type within the provisioned type: "
                "engineering/general degree/polytechnic for colleges, "
                "government/aided/private for schools, and so on. "
                "Selected by the institution, never by the platform."
            ),
            validator=_validate_institution_subtype,
        ),
        SettingSpec(
            key="institution_logo_storage_path",
            value_type=SettingType.STRING,
            default="",
            description=(
                "Artifact storage path of the institution's own logo, uploaded "
                "by the institution admin from the profile setup step."
            ),
            validator=_validate_logo_path,
        ),
        SettingSpec(
            key="infrastructure_blocks",
            value_type=SettingType.STRING_LIST,
            default=[],
            description=(
                "The institution's own physical/organisational blocks — "
                "buildings, hostels, wings or campus blocks. Recorded and "
                "owned by the institution admin, never by the platform."
            ),
            validator=_validate_infrastructure_blocks,
        ),
        SettingSpec(
            key="class_levels",
            value_type=SettingType.STRING_LIST,
            default=[],
            description=(
                "Ordered class levels / years of study as the institution "
                "names them (Class 10, Inter I, 1st Year B.Tech, and so on). "
                "Tenant-owned: sections, class displays and the timetable "
                "filter use these labels, never the admission batch year. "
                "Until saved, the archetype seed supplies sensible defaults."
            ),
            validator=_validate_class_levels,
        ),
        SettingSpec(
            key="institution_bands",
            value_type=SettingType.STRING_LIST,
            default=[],
            description=(
                "Which part of the education ladder this institution serves. "
                "Schools may select pre-primary, primary 1–5, middle 6–8, "
                "secondary 9–10, senior-secondary 11–12, a combined 6–10 "
                "school, or composite K–12; colleges/universities select "
                "diploma, UG, PG or university-with-colleges; coaching "
                "centres select their own variants. Chosen by the super "
                "admin in the setup draft, shown read-only to the institution."
            ),
            validator=_validate_institution_bands,
        ),
        SettingSpec(
            key="admission_types",
            value_type=SettingType.STRING_LIST,
            default=list(ARCHETYPE_ADMISSION_TYPES["k12_school"]),
            description=(
                "Admission types this institution offers (how a student "
                "enters: Regular, Lateral Entry, Transfer / Migration, "
                "Re-admission, Spot Admission, or a custom label). Until "
                "the institution saves its own list in setup, the seed "
                "comes from its archetype: schools get Regular/Transfer/"
                "Re-admission, colleges and universities also get Lateral "
                "Entry. The admission form offers only these."
            ),
            validator=_validate_admission_types,
        ),
        SettingSpec(
            key="admission_quotas",
            value_type=SettingType.STRING_LIST,
            default=list(ARCHETYPE_ADMISSION_QUOTAS["k12_school"]),
            description=(
                "Reservation/category basis tracked by this institution "
                "(General/OBC/SC/ST/EWS for schools; Convenor, Management, "
                "NRI and Foreign categories for higher education). Separate "
                "from admission type and service. An empty list disables "
                "the quota field in the admission form."
            ),
            validator=_validate_admission_quotas,
        ),
        SettingSpec(
            key="admission_services",
            value_type=SettingType.STRING_LIST,
            default=["DayScholar", "Residential", "Semi-Residential", "Transport"],
            description=(
                "Admission categories/services this institution offers "
                "(e.g. DayScholar, Residential, Semi-Residential, Transport). "
                "The admission forms offer only these, so setup decides what "
                "the office can pick."
            ),
            validator=_validate_admission_services,
        ),
        SettingSpec(
            key="admission_edit_locks",
            value_type=SettingType.JSON,
            default={},
            description=(
                "Admin-controlled read-only areas on the admission edit screen. "
                "A true value locks that area (direct text display, backend refuses changes)."
            ),
            validator=_validate_admission_edit_locks,
        ),
    )
}


def spec_for(key: str) -> SettingSpec:
    try:
        return REGISTRY[key]
    except KeyError as exc:
        raise UnknownSettingError(f"Unknown setting {key!r}") from exc


def _coerce(spec: SettingSpec, value: Any) -> Any:
    """Type-check then validate. Never silently repairs."""
    if spec.value_type is SettingType.STRING:
        if not isinstance(value, str):
            raise InvalidSettingValueError(f"{spec.key} must be a string")
        coerced: Any = value
    elif spec.value_type is SettingType.INTEGER:
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidSettingValueError(f"{spec.key} must be an integer")
        coerced = value
    elif spec.value_type is SettingType.FLOAT:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InvalidSettingValueError(f"{spec.key} must be a number")
        coerced = float(value)
    elif spec.value_type is SettingType.BOOLEAN:
        if not isinstance(value, bool):
            raise InvalidSettingValueError(f"{spec.key} must be a boolean")
        coerced = value
    elif spec.value_type is SettingType.STRING_LIST:
        if not isinstance(value, (list, tuple)) or not all(
            isinstance(v, str) for v in value
        ):
            raise InvalidSettingValueError(f"{spec.key} must be a list of strings")
        coerced = list(value)
    elif spec.value_type is SettingType.JSON:
        if not isinstance(value, (dict, list)):
            raise InvalidSettingValueError(
                f"{spec.key} must be an object or an array"
            )
        try:
            encoded = json.dumps(
                value, sort_keys=True, separators=(",", ":"), default=str
            )
        except (TypeError, ValueError) as exc:
            raise InvalidSettingValueError(
                f"{spec.key} must be JSON-serialisable"
            ) from exc
        if len(encoded.encode("utf-8")) > _MAX_JSON_BYTES:
            raise InvalidSettingValueError(
                f"{spec.key} exceeds the {_MAX_JSON_BYTES}-byte limit"
            )
        # Store a detached canonical copy so later mutation of the caller's
        # object cannot change what was validated.
        coerced = json.loads(encoded)
    else:  # pragma: no cover - registry is closed
        raise InvalidSettingValueError(f"{spec.key} has an unsupported type")

    if spec.validator is not None:
        coerced = spec.validator(coerced)
    return coerced


# ── resolution ────────────────────────────────────────────────────────
async def _rows_for(
    session: AsyncSession, institution_id: str, key: str
) -> list[InstitutionSetting]:
    stmt = scope_select(
        select(InstitutionSetting).where(
            InstitutionSetting.institution_id == institution_id,
            InstitutionSetting.key == key,
        ),
        InstitutionSetting,
    )
    return list((await session.execute(stmt)).scalars().all())


def _rank(scope_type: str) -> int:
    """0 = most specific. Unknown scopes sort last."""
    try:
        return SCOPE_ORDER.index(SettingScope(scope_type))
    except ValueError:
        return len(SCOPE_ORDER)


async def resolve_setting(
    session: AsyncSession,
    key: str,
    *,
    scope_chain: list[tuple[str, str | None]] | None = None,
    institution_id: str | None = None,
    exact_scope: bool = False,
) -> Any:
    """Resolve a setting, most specific scope first, then the default.

    ``scope_chain`` is an ordered list of ``(scope_type, scope_id)`` pairs,
    most specific first. Callers build it with :func:`app.core.scope.scope_chain`.
    """
    spec = spec_for(key)

    def default() -> Any:
        # Mutable defaults (lists, objects) must never be handed out by
        # reference: one caller mutating the registry would leak into every
        # tenant. Scalars are immutable, so only container types need a copy.
        if isinstance(spec.default, (dict, list)):
            return copy.deepcopy(spec.default)
        return spec.default

    if institution_id is None:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        if ctx is None:
            return default()
        institution_id = ctx.tenant_id

    rows = await _rows_for(session, institution_id, key)
    if not rows:
        # No scoped override: fall back to the authoritative column on the
        # institution row when the registry declares one. This keeps identity
        # and policy in one place instead of two defaults that can drift (A1).
        if spec.institution_column:
            from app.models.institution import Institution

            inst = await session.get(Institution, institution_id)
            if inst is not None:
                value = getattr(inst, spec.institution_column, None)
                if value is not None:
                    return _coerce(spec, value)
        if key == "class_levels":
            archetype = await resolve_setting(
                session, "tenant_archetype", institution_id=institution_id
            )
            seed = ARCHETYPE_CLASS_LEVELS.get(str(archetype or ""))
            return list(seed) if seed else list(spec.default)
        if key == "admission_types":
            # No explicit override saved yet: seed from the tenant's
            # archetype so a school is never offered Lateral Entry and a
            # college always is, until setup decides otherwise.
            archetype = await resolve_setting(
                session, "tenant_archetype", institution_id=institution_id
            )
            seed = ARCHETYPE_ADMISSION_TYPES.get(str(archetype or ""))
            return list(seed) if seed else list(spec.default)
        if key == "admission_quotas":
            archetype = await resolve_setting(
                session, "tenant_archetype", institution_id=institution_id
            )
            seed = ARCHETYPE_ADMISSION_QUOTAS.get(str(archetype or ""))
            return list(seed) if seed else list(spec.default)
        return default()

    by_scope = {(r.scope_type, r.scope_id): r for r in rows}

    # Admin settings reads must not pick up another scope's row: an
    # institution-level read stays the institution's own value even when a
    # program has overridden the same key.
    if exact_scope:
        wanted = scope_chain[0] if scope_chain else ("institution", None)
        row = by_scope.get(wanted)
        if row is not None:
            return row.value
        if spec.institution_column:
            from app.models.institution import Institution

            inst = await session.get(Institution, institution_id)
            if inst is not None:
                value = getattr(inst, spec.institution_column, None)
                if value is not None:
                    return _coerce(spec, value)
        return spec.default

    # Walk the caller's chain, most specific first.
    for scope_type, scope_id in scope_chain or []:
        row = by_scope.get((scope_type, scope_id))
        if row is not None:
            return row.value

    # Then any row the caller did not name, still most-specific first.
    for row in sorted(rows, key=lambda r: _rank(r.scope_type)):
        return row.value

    return default()


async def get_setting(
    key: str,
    *,
    scope_chain: list[tuple[str, str | None]] | None = None,
    session: AsyncSession | None = None,
    exact_scope: bool = False,
) -> Any:
    """Read a setting. Convenience wrapper over :func:`resolve_setting`."""
    if session is not None:
        return await resolve_setting(
            session, key, scope_chain=scope_chain, exact_scope=exact_scope
        )

    factory = get_session_factory()
    async with factory() as own:
        return await resolve_setting(
            own, key, scope_chain=scope_chain, exact_scope=exact_scope
        )


async def set_setting(
    key: str,
    value: Any,
    *,
    scope_type: str = "institution",
    scope_id: str | None = None,
    actor_id: str | None = None,
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    """Store a tenant's override of a registered key."""
    spec = spec_for(key)
    coerced = _coerce(spec, value)

    if session is not None:
        return await _set_in(
            session,
            spec,
            coerced,
            scope_type=scope_type,
            scope_id=scope_id,
            actor_id=actor_id,
        )

    factory = get_session_factory()
    async with factory() as own:
        out = await _set_in(
            own,
            spec,
            coerced,
            scope_type=scope_type,
            scope_id=scope_id,
            actor_id=actor_id,
        )
        await own.commit()
        return out


async def _set_in(
    session: AsyncSession,
    spec: SettingSpec,
    value: Any,
    *,
    scope_type: str,
    scope_id: str | None,
    actor_id: str | None,
) -> dict[str, Any]:
    try:
        SettingScope(scope_type)
    except ValueError as exc:
        raise InvalidSettingValueError(f"Unknown scope type {scope_type!r}") from exc

    stmt = scope_select(
        select(InstitutionSetting).where(
            InstitutionSetting.key == spec.key,
            InstitutionSetting.scope_type == scope_type,
        ),
        InstitutionSetting,
    )
    if scope_id is not None:
        stmt = stmt.where(InstitutionSetting.scope_id == scope_id)
    else:
        stmt = stmt.where(InstitutionSetting.scope_id.is_(None))

    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        row = InstitutionSetting(
            key=spec.key,
            scope_type=scope_type,
            scope_id=scope_id,
            value=value,
            updated_by=actor_id,
        )
        stamp_instance(row)
        session.add(row)
    else:
        row.value = value
        row.updated_by = actor_id
        row.updated_at = datetime.now(UTC)
    await session.flush()
    return {
        "key": spec.key,
        "value": value,
        "scope_type": scope_type,
        "scope_id": scope_id,
    }


def registered_keys() -> list[dict[str, Any]]:
    """The registry, for an admin screen or an API listing."""
    return [
        {
            "key": s.key,
            "type": s.value_type.value,
            "default": s.default,
            "description": s.description,
        }
        for s in sorted(REGISTRY.values(), key=lambda s: s.key)
    ]


__all__ = [
    "REGISTRY",
    "SCOPE_ORDER",
    "InvalidSettingValueError",
    "SettingError",
    "SettingScope",
    "SettingSpec",
    "SettingType",
    "UnknownSettingError",
    "get_setting",
    "registered_keys",
    "resolve_setting",
    "set_setting",
    "spec_for",
]
