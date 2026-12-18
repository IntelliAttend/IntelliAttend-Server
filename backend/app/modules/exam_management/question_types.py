"""Authoritative question-kind registry for examination papers.

The catalogue data is shared with the admin panel as strict JSON. The frontend
parity test asserts that both copies are identical; this module turns the data
into the small set of lookups the API and PDF renderer need.

Important invariants:

* ``QUESTION_KIND_IDS`` contains every semantic kind the editor may store.
* ``LEGACY_KIND_MAP`` accepts values written before the registry existed
  (``mcq``) without rewriting stored content.
* ``api_type`` always maps onto the six-value ``QUESTION_TYPES`` bucket, so the
  database CHECK constraint never changes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_CATALOGUE_PATH = Path(__file__).with_name("question_types.json")

with _CATALOGUE_PATH.open(encoding="utf-8") as _handle:
    CATALOGUE: list[dict[str, Any]] = json.load(_handle)

CATALOGUE_BY_ID: dict[str, dict[str, Any]] = {
    entry["id"]: entry for entry in CATALOGUE
}

QUESTION_KIND_IDS: frozenset[str] = frozenset(CATALOGUE_BY_ID)

QUESTION_CATEGORIES: tuple[str, ...] = (
    "objective",
    "picture",
    "descriptive",
    "mathematical",
    "technical",
    "comprehension",
    "practical",
)

EDUCATION_LEVELS: tuple[str, ...] = (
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

DEFAULT_QUESTION_KIND = "descriptive"

#: Kinds written by Phase A clients before the registry existed.
LEGACY_KIND_MAP: dict[str, str] = {"mcq": "mcq_single"}


def is_known_kind(value: Any) -> bool:
    """True for a registry id or an accepted legacy id."""
    return isinstance(value, str) and (
        value in QUESTION_KIND_IDS or value in LEGACY_KIND_MAP
    )


def normalise_kind(value: Any) -> str | None:
    """Return the canonical registry id, or ``None`` for an unknown value."""
    if not isinstance(value, str) or not value:
        return None
    if value in QUESTION_KIND_IDS:
        return value
    return LEGACY_KIND_MAP.get(value)


def derive_kind_from_api(api_type: Any, format_value: Any = None) -> str:
    """The pre-registry mapping used when ``_ia.kind`` is absent."""
    if format_value == "practical":
        return "practical"
    if api_type == "mcq":
        return "mcq_single"
    if api_type == "numerical":
        return "numerical"
    if api_type == "short_answer":
        return "short_answer"
    if api_type == "long_answer":
        return "long_answer"
    return "descriptive"


def content_kind(content_json: Any) -> str | None:
    """Read ``content_json._ia.kind`` without assuming a well-formed document."""
    if not isinstance(content_json, dict):
        return None
    meta = content_json.get("_ia")
    if not isinstance(meta, dict):
        return None
    value = meta.get("kind")
    return value if isinstance(value, str) and value else None


def resolved_kind(content_json: Any, api_type: Any = None) -> str:
    """Canonical kind for stored content, deriving it when absent."""
    explicit = content_kind(content_json)
    canonical = normalise_kind(explicit)
    if canonical:
        return canonical
    meta = content_json.get("_ia") if isinstance(content_json, dict) else None
    format_value = meta.get("format") if isinstance(meta, dict) else None
    return derive_kind_from_api(api_type, format_value)


def api_type_for_kind(kind: Any) -> str | None:
    canonical = normalise_kind(kind)
    if canonical is None:
        return None
    return CATALOGUE_BY_ID[canonical]["apiType"]


def default_marks_for_kind(kind: Any) -> int | None:
    canonical = normalise_kind(kind)
    if canonical is None:
        return None
    return int(CATALOGUE_BY_ID[canonical]["defaultMarks"])


def validate_content_kind(content_json: Any) -> str | None:
    """Return an unknown explicit kind, otherwise ``None``.

    Absent kinds are fine (legacy content derives one); present-but-unknown
    kinds are rejected by the save path with ``UNKNOWN_QUESTION_KIND``.
    """
    explicit = content_kind(content_json)
    if explicit is None:
        return None
    if is_known_kind(explicit):
        return None
    return explicit
