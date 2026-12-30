"""One canonical write model for admissions.

Typed child tables (``student_guardians``, ``student_addresses``) are the
source of truth. Flat columns on ``admissions`` are **derived read mirrors**
for legacy consumers (lists, print, OTP, parent links), never an independent
input. ``normalize_admission_payload`` is the single anti-corruption layer
called by both the create and update write paths, so the office wizard, public
portal, unified commit and admin editor all produce identical canonical rows.

``derive_flat_mirrors`` runs in the same database transaction after the typed
sync, so mirrors can never drift from their authoritative rows.
"""

from __future__ import annotations

from typing import Any

from app.models.admission import Admission

GUARDIAN_FLAT_FIELDS = (
    "guardian_name", "guardian_relation", "guardian_phone",
    "guardian_email", "guardian_occupation",
)
ADDRESS_FLAT_FIELDS = ("address", "city", "state_name", "pincode")


def _present(data: dict[str, Any], fields: tuple[str, ...]) -> bool:
    return any(
        isinstance(data.get(f), str) and data[f].strip() for f in fields
    )


def normalize_admission_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Promote legacy flat guardian/address input into canonical child rows.

    An explicit typed list (including ``[]`` to clear) is authoritative and
    never overwritten. Only a missing typed key is hydrated from flat columns.
    """
    out = dict(data)
    if out.get("guardians") is None and isinstance(out.get("guardian_name"), str) and out["guardian_name"].strip():
        out["guardians"] = [{
            "name": (out.get("guardian_name") or "").strip() or None,
            "relation": out.get("guardian_relation"),
            "mobile_phone": out.get("guardian_phone"),
            "email": out.get("guardian_email"),
            "occupation": out.get("guardian_occupation"),
            "is_primary": True,
        }]
    if out.get("addresses") is None and _present(out, ADDRESS_FLAT_FIELDS):
        out["addresses"] = [{
            "kind": "correspondence",
            "street": out.get("address"),
            "city": out.get("city"),
            "state_name": out.get("state_name"),
            "pincode": out.get("pincode"),
        }]
    return out


def derive_flat_mirrors(
    admission: Admission,
    guardians: list[dict[str, Any]] | None,
    addresses: list[dict[str, Any]] | None,
) -> None:
    """Recompute flat columns strictly from canonical typed rows."""
    if guardians is not None:
        primary = next(
            (g for g in guardians if g.get("is_primary")),
            guardians[0] if guardians else None,
        )
        admission.guardian_name = primary.get("name") if primary else None
        admission.guardian_relation = primary.get("relation") if primary else None
        admission.guardian_phone = primary.get("mobile_phone") if primary else None
        admission.guardian_email = primary.get("email") if primary else None
        admission.guardian_occupation = primary.get("occupation") if primary else None
    if addresses is not None:
        correspondence = next(
            (a for a in addresses if a.get("kind") == "correspondence"),
            addresses[0] if addresses else None,
        )
        parts = (
            [correspondence.get("house_no"), correspondence.get("street")]
            if correspondence else []
        )
        admission.address = ", ".join(str(p) for p in parts if p) or None
        admission.city = correspondence.get("city") if correspondence else None
        admission.state_name = correspondence.get("state_name") if correspondence else None
        admission.pincode = correspondence.get("pincode") if correspondence else None
