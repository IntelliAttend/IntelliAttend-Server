"""Pure canonical hashing of the five onboarding gates.

Decision 51: the digest must bind every logical fact (including each asset's
sha256) while ignoring volatile metadata (storage keys, created_at,
verified_at). Equivalent timestamps in different offsets and equivalent numeric
forms must hash identically. No DB, network or clock access.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Mapping

from app.services.onboarding.gate_validator import OnboardingGatesPayload

_VOLATILE_KEYS: frozenset[str] = frozenset({"storage_key", "created_at", "verified_at"})


def _utc(value: datetime) -> str:
    """Canonical UTC ISO-8601; equivalent offsets for one instant agree."""
    if value.tzinfo is None:
        return value.isoformat()
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value: Decimal | int | float) -> str:
    """5000, 5000.00 and 5E+3 all render as '5000'."""
    return format(Decimal(str(value)).normalize(), "f")


def _clean(value: Any) -> Any:
    """Recursively drop volatile metadata and normalize typed scalars."""
    if isinstance(value, Mapping):
        return {key: _clean(item) for key, item in value.items() if key not in _VOLATILE_KEYS}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    if isinstance(value, datetime):
        return _utc(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return _number(value)
    return value


def canonical_onboarding_payload(payload: OnboardingGatesPayload) -> dict[str, Any]:
    """Return a deterministic plain dict, never mutating the input model."""
    data = payload.model_dump(mode="python")

    # Sort set-like collections before recursive cleaning.
    legal = data["legal"]
    legal["pending_exceptions"] = sorted(
        legal["pending_exceptions"], key=lambda item: item["field"]
    )
    financial = data["financial"]
    financial["firms"] = sorted(
        financial["firms"], key=lambda item: str(item["code"]).casefold()
    )
    financial["counters"] = sorted(
        financial["counters"], key=lambda item: item["series_key"]
    )
    comms = data["comms"]
    comms["sms"]["dlt_template_ids"] = sorted(comms["sms"]["dlt_template_ids"])

    notices = data["compliance"]["notices_by_lang"]
    data["compliance"]["notices_by_lang"] = {key: notices[key] for key in sorted(notices)}
    return _clean(data)


def canonical_onboarding_json(payload: OnboardingGatesPayload) -> str:
    return json.dumps(
        canonical_onboarding_payload(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def compute_onboarding_payload_sha256(payload: OnboardingGatesPayload) -> str:
    return hashlib.sha256(canonical_onboarding_json(payload).encode("utf-8")).hexdigest()
