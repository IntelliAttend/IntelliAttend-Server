"""Idempotent backfill from legacy flat / JSON admission data into canonical rows.

Typed child tables are authoritative. This runs once from an Alembic migration
with ``app.current_platform = 'true'`` (RLS bypass) to hydrate historical
admissions whose parent/address/additional details were imported into flat
``admissions`` columns and ``onboarding_attestations`` JSON only.

Existing active typed rows are never overwritten: a re-run is a no-op for any
admission that already has canonical rows, and flat mirrors are recomputed from
those canonical rows so both representations agree.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.additional_info import StudentAdditionalInfo
from app.models.admission import Admission
from app.models.admission_info import StudentAddress, StudentGuardian
from app.services.admission_canonical import derive_flat_mirrors

_EMPTY_SENTINELS = frozenset({"", "0", "0.00", "none", "null"})

# source_record column -> StudentAdditionalInfo column
_SOURCE_ADDITIONAL_MAP = {
    "Aadhaar Card No": "aadhaar_card_no",
    "PAN Card No": "pan_ration_card_no",
    "Mother Aadhaar No": "mother_aadhaar_no",
    "Father Aadhaar No": "father_aadhaar_no",
    "Mother Bank Name": "bank_name",
    "Mother Bank IFSC": "ifsc_code",
    "2nd Lang": "second_language",
    "3nd Lang": "third_language",
    "Mother Tongue": "mother_tongue",
    "Religion": "religion",
    "Caste": "caste",
    "Caste Category": "caste_category",
    "Birth Place": "place_of_birth",
    "Child Id": "child_id",
    "NCC No": "ncc_no",
    "Identification Mark 1": "identification_mark_1",
    "Identification Mark 2": "identification_mark_2",
}


def _fit(model: type, field: str, value: Any) -> str | None:
    """Normalise an imported string and respect the target column length."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in _EMPTY_SENTINELS:
        return None
    column = getattr(model, field).property.columns[0]
    length = getattr(column.type, "length", None)
    return text[:length] if length else text


def _guardian_dict(row: StudentGuardian) -> dict[str, Any]:
    return {
        "name": row.name,
        "relation": row.relation,
        "mobile_phone": row.mobile_phone,
        "email": row.email,
        "occupation": row.occupation,
        "is_primary": bool(row.is_primary),
    }


def _address_dict(row: StudentAddress) -> dict[str, Any]:
    return {
        "kind": row.kind,
        "house_no": row.house_no,
        "street": row.street,
        "city": row.city,
        "state_name": row.state_name,
        "country": row.country,
        "pincode": row.pincode,
    }


def backfill_legacy_admissions(session: Session) -> dict[str, int]:
    """Hydrate canonical child rows where absent and reconcile flat mirrors."""
    counts = {"guardians": 0, "addresses": 0, "additional_info": 0}
    for admission in session.scalars(select(Admission)).all():  # audit-exempt: cross-tenant backfill iterates every institution explicitly
        attestations = admission.onboarding_attestations
        oa = attestations if isinstance(attestations, dict) else {}
        source = oa.get("source_record")
        sr = source if isinstance(source, dict) else {}

        # ── Guardians: Father + Mother from import JSON, flat fallback ──
        existing_g = session.scalars(
            select(StudentGuardian).where(
                StudentGuardian.institution_id == admission.institution_id,
                StudentGuardian.admission_id == admission.id,
                StudentGuardian.deleted_at.is_(None),
            )
        ).all()
        if not existing_g:
            candidates: list[dict[str, Any]] = []
            for relation, name_key, phone_key, sheet_key in (
                ("Father", "father_name", "father_phone", "Father Name"),
                ("Mother", "mother_name", "mother_phone", "Mother Name"),
            ):
                name = _fit(StudentGuardian, "name", oa.get(name_key) or sr.get(sheet_key))
                if name:
                    candidates.append({
                        "name": name,
                        "relation": relation,
                        "mobile_phone": _fit(StudentGuardian, "mobile_phone", oa.get(phone_key)),
                        "email": None,
                        "occupation": None,
                        "is_primary": False,
                    })
            flat_name = _fit(StudentGuardian, "name", admission.guardian_name)
            if flat_name:
                match = next(
                    (
                        c for c in candidates
                        if c["name"] == flat_name
                        and (not admission.guardian_relation or c["relation"] == admission.guardian_relation)
                    ),
                    None,
                )
                if match is not None:
                    match["mobile_phone"] = match["mobile_phone"] or _fit(
                        StudentGuardian, "mobile_phone", admission.guardian_phone
                    )
                    match["email"] = _fit(StudentGuardian, "email", admission.guardian_email)
                    match["occupation"] = _fit(StudentGuardian, "occupation", admission.guardian_occupation)
                else:
                    candidates.append({
                        "name": flat_name,
                        "relation": _fit(StudentGuardian, "relation", admission.guardian_relation),
                        "mobile_phone": _fit(StudentGuardian, "mobile_phone", admission.guardian_phone),
                        "email": _fit(StudentGuardian, "email", admission.guardian_email),
                        "occupation": _fit(StudentGuardian, "occupation", admission.guardian_occupation),
                        "is_primary": False,
                    })
            if candidates:
                primary = (
                    next((c for c in candidates if c["relation"] == admission.guardian_relation), None)
                    if admission.guardian_relation else None
                )
                primary = primary or next((c for c in candidates if c["relation"] == "Father"), candidates[0])
                primary["is_primary"] = True
                for candidate in candidates:
                    session.add(StudentGuardian(
                        admission_id=admission.id,
                        institution_id=admission.institution_id,
                        student_id=admission.student_id,
                        **candidate,
                    ))
                counts["guardians"] += len(candidates)
                session.flush()
        current_g = session.scalars(
            select(StudentGuardian).where(
                StudentGuardian.institution_id == admission.institution_id,
                StudentGuardian.admission_id == admission.id,
                StudentGuardian.deleted_at.is_(None),
            )
        ).all()
        derive_flat_mirrors(admission, [_guardian_dict(g) for g in current_g], None)

        # ── Addresses: correspondence from flat / sheet street fields ──
        existing_a = session.scalars(
            select(StudentAddress).where(
                StudentAddress.institution_id == admission.institution_id,
                StudentAddress.admission_id == admission.id,
                StudentAddress.deleted_at.is_(None),
            )
        ).all()
        if not existing_a:
            fields = {
                "house_no": _fit(StudentAddress, "house_no", sr.get("Present HNo")),
                "street": _fit(StudentAddress, "street", sr.get("Present Street") or admission.address),
                "city": _fit(StudentAddress, "city", sr.get("Present City") or admission.city),
                "state_name": _fit(StudentAddress, "state_name", sr.get("Present State") or admission.state_name),
                "country": _fit(StudentAddress, "country", sr.get("Present Country")),
                "pincode": _fit(StudentAddress, "pincode", sr.get("Present PinCode") or admission.pincode),
            }
            if any(fields.values()):
                session.add(StudentAddress(
                    admission_id=admission.id,
                    institution_id=admission.institution_id,
                    student_id=admission.student_id,
                    kind="correspondence",
                    **fields,
                ))
                counts["addresses"] += 1
                session.flush()
        current_a = session.scalars(
            select(StudentAddress).where(
                StudentAddress.institution_id == admission.institution_id,
                StudentAddress.admission_id == admission.id,
                StudentAddress.deleted_at.is_(None),
            )
        ).all()
        derive_flat_mirrors(admission, None, [_address_dict(a) for a in current_a])

        # ── Additional info from the imported sheet's canonical mapping ──
        mapped = {
            column: _fit(StudentAdditionalInfo, column, sr.get(sheet_key))
            for sheet_key, column in _SOURCE_ADDITIONAL_MAP.items()
        }
        mapped = {k: v for k, v in mapped.items() if v is not None}
        if mapped and session.scalar(
            select(StudentAdditionalInfo.id).where(
                StudentAdditionalInfo.institution_id == admission.institution_id,
                StudentAdditionalInfo.admission_id == admission.id
            )
        ) is None:
            session.add(StudentAdditionalInfo(
                admission_id=admission.id,
                institution_id=admission.institution_id,
                student_id=admission.student_id,
                **mapped,
            ))
            counts["additional_info"] += 1

    session.flush()
    return counts
