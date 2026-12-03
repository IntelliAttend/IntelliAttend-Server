"""Display masking for personally identifiable information.

PII is stored encrypted at rest (filesystem-level) and is never mutated by
these helpers — masking is applied only when building a response payload or
rendering a value in the admin panel. Every masked field shows the last four
characters only, with the remainder replaced by a bullet.

Rule: see ``docs/PII_HANDLING_POLICY.md`` and the SKOOL4U export boundary —
Aadhaar, PAN, bank account and IFSC may never be seeded with real values or
exported in the clear.
"""

from __future__ import annotations


def mask_last4(value: str | None, *, keep: int = 4) -> str | None:
    """Return ``value`` with all but the last ``keep`` characters masked.

    Short values (length <= keep) are returned unchanged — masking them would
    hide the whole value and provide no useful signal to the operator.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text or len(text) <= keep:
        return text or None
    return "\u2022" * (len(text) - keep) + text[-keep:]


def mask_pan(value: str | None) -> str | None:
    """PAN is 10 characters; show the last 4."""
    return mask_last4(value, keep=4)


def mask_aadhaar(value: str | None) -> str | None:
    """Aadhaar is 12 digits; show the last 4."""
    return mask_last4(value, keep=4)


def mask_bank_account(value: str | None) -> str | None:
    """Bank account numbers vary in length; show the last 4."""
    return mask_last4(value, keep=4)


def mask_ifsc(value: str | None) -> str | None:
    """IFSC is 11 characters; show the last 4."""
    return mask_last4(value, keep=4)


__all__ = [
    "mask_last4",
    "mask_pan",
    "mask_aadhaar",
    "mask_bank_account",
    "mask_ifsc",
]
