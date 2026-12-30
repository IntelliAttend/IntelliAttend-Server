"""AdmissionService - the spine from enquiry to enrolment.

Stage 0  create_enquiry   allocate an application number, open the flow
Stage 1  agree_fee       agree the fee structure
Stage 2  approve         the approver signs
Stage 3  enrol           allocate the admission number, create the student,
                         seat them, and fire ``admission.committed``

Every state change goes through WorkflowEngine, so the rules live in seeded
transitions rather than in this file. The cross-module effects of enrolment
are published as one event and delivered by subscribers - the SKOOL4U way of
calling three different completion handlers by hand is exactly the pattern
this replaces.
"""

from __future__ import annotations

import logging
import re
import time as _time
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.identity import student_identity
from app.core.outbox import Outbox
from app.core.pii import mask_pan
from app.core.settings import get_setting
from app.core.tenancy.context import get_tenant_context
from app.core.tenancy.repository import guard_fetch_or_none, scope_select, stamp_instance
from app.core.time import now, utc_now
from app.core.workflow import WorkflowEngine
from app.models.academic_term import AcademicTerm
from app.models.additional_info import StudentAdditionalInfo
from app.models.admission import Admission
from app.models.admission_info import AdmissionContact, StudentAddress, StudentGuardian
from app.models.campus import Campus
from app.models.department import Program, Section
from app.models.document import StudentDocument
from app.models.family_photo import StudentFamilyPhoto
from app.models.medical_record import (
    StudentIllnessRecord,
    StudentMedicalNote,
    StudentMedicalObservation,
)
from app.models.office_use import StudentOfficeFlag, StudentOfficeUse
from app.models.sibling import StudentSibling
from app.models.student_note import StudentNote
from app.models.user import User
from app.services.guardian_otp import (
    GuardianOtpRequiredError,
    GuardianOtpService,
    consume_verified_phone,
    guardian_phone_otp_required,
)
from app.services.system.document_series_service import DocumentSeriesService

logger = logging.getLogger(__name__)


def _log_phase(phase: str, started: float, admission_id: str | None = None) -> None:
    """Structured phase timing; warn when a commit phase slows past 2s (F2)."""
    elapsed = round(_time.perf_counter() - started, 3)
    payload = {"phase": phase, "elapsed_s": elapsed, "admission_id": admission_id}
    if elapsed > 2:
        logger.warning("admission commit phase slow %s: %.2fs", phase, elapsed, extra=payload)
    else:
        logger.debug("admission commit phase %s: %.3fs", phase, elapsed, extra=payload)


WORKFLOW_CODE = "admission.approval"
APPLICATION_SERIES = "application"
ADMISSION_SERIES = "admission"

# Mandatory documents for approval. Keys match the document-type labels the
# office UI offers (doc_type/document_title are set to the same value there).
REQUIRED_DOCUMENTS: tuple[tuple[str, str], ...] = (
    ("birth_certificate", "Birth Certificate"),
    ("transfer_certificate", "Transfer Certificate"),
    ("student_aadhaar", "Student Aadhaar"),
    ("passport_photo", "Passport Photo"),
    ("previous_report_card", "Previous Report Card"),
)

# Entry-page tabs in display order. Onboarding progress = completed / total;
# 100% means the student is fully onboarded (admission info is captured by
# the wizard, the rest is completed on the entry screen).
ONBOARDING_TABS = (
    "admission_info",
    "additional_info",
    "fee_record",
    "medical",
    "sibling",
    "office_use",
    "documents",
    "family_photos",
    "notes",
    "subjects",
)

# Tabs an office user may attest as "nothing to record" (no medical
# conditions, no siblings, no notes, no family photo) instead of leaving
# progress stranded below 100% for a truthfully empty section.
ATTESTABLE_TABS = {"medical", "siblings", "notes", "family_photos"}


class AdmissionError(Exception):
    """Base class for admission failures."""

class AdmissionNotFoundError(AdmissionError):
    """No admission matched."""

class AdmissionStateError(AdmissionError):
    """The requested operation is not legal in the current state."""

# Institution-admin locks: each area maps to the payload/current-detail fields
# whose change must be refused when that area is marked read-only.
ADMISSION_LOCK_FIELDS: dict[str, tuple[str, ...]] = {
    "admission_number": ("admission_no",),
    "roll_number": ("roll_number",),
    "admission_dates": ("admission_date", "date_of_joining"),
    "student_contact": (
        "student_name", "first_name", "middle_name", "last_name", "surname",
        "full_name", "house_name", "dob", "gender", "blood_group",
        "student_mobile", "student_email", "performance_contact",
        "emergency_contact", "contact_emails",
    ),
    "course_placement": (
        "programme_id", "class_level", "section_id", "academic_year", "term_id",
        "campus_id", "admission_type", "category", "quota", "branch",
        "study_session", "batch_year", "batch_id",
    ),
    "hostel_transport": (),  # office_use hostel/transport keys
    "guardians": (
        "guardians", "guardian_name", "guardian_relation", "guardian_phone",
        "guardian_email", "guardian_occupation",
    ),
    "addresses": ("addresses", "address", "city", "state_name", "pincode"),
    "additional_info": ("additional_info", "contacts"),
    "medical": (
        "medical_note", "medical_observations", "illness_records",
        "allergies", "chronic_conditions", "medication", "medical_notes",
    ),
    "siblings": ("siblings",),
    "office_use": ("source", "campaign", "counsellor", "enquiry_fee", "remarks"),
    "documents": ("documents", "attachment_ids"),
    "family_photos": ("family_photos",),
    "notes": ("notes",),
    "fee_record": ("fee_structure_id",),
}
OFFICE_FACILITY_FIELDS = ("hostel_allotted", "transport_allotted", "bus_route", "stage")
MASKED_COMPARE_FIELDS = frozenset({
    "aadhaar_card_no", "pan_ration_card_no", "father_aadhaar_no",
    "mother_aadhaar_no", "mother_bank_acc_no", "ifsc_code", "pancard_no",
})


def _norm_lock_value(value: Any) -> Any:
    """Normalise a submitted value and the serialized DB value for comparison."""
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            k: norm
            for k, v in value.items()
            if k not in ("id", "created_at", "updated_at") and k not in MASKED_COMPARE_FIELDS
            and (norm := _norm_lock_value(v)) not in (None, "", [], {})
        }
    if isinstance(value, (list, tuple)):
        return [_norm_lock_value(v) for v in value]
    if isinstance(value, str):
        return value.strip() or None
    return value


def _locked_area_changes(area: str, data: dict[str, Any], current: dict[str, Any]) -> list[str]:
    office_in = _norm_lock_value(data.get("office_use")) if "office_use" in data else {}
    office_cur = _norm_lock_value(current.get("office_use"))
    office_in = office_in if isinstance(office_in, dict) else {}
    office_cur = office_cur if isinstance(office_cur, dict) else {}
    fields = list(ADMISSION_LOCK_FIELDS[area])
    if area == "hostel_transport":
        fields = list(OFFICE_FACILITY_FIELDS)
    if area == "office_use":
        fields = [f for f in fields if f in data]
    if area == "fee_record":
        fields += [
            f for f in ("programme_id", "campus_id", "academic_year", "category")
            if f in data
        ]

    changed: list[str] = []
    if area in ("hostel_transport", "office_use") and "office_use" in data:
        for key in office_in:
            is_facility = key in OFFICE_FACILITY_FIELDS
            if (area == "hostel_transport") != is_facility:
                continue
            if office_in[key] != office_cur.get(key):
                changed.append(f"office_use.{key}")
    if area == "fee_record":
        for key in OFFICE_FACILITY_FIELDS:
            if key in office_in and office_in[key] != office_cur.get(key):
                changed.append(f"office_use.{key}")
    for field in fields:
        if field not in data:
            continue
        if _norm_lock_value(data.get(field)) != _norm_lock_value(current.get(field)):
            changed.append(field)
    return changed


class AdmissionService:
    """Stateless helpers over the admissions table."""

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _valid_attachment_key(
        key: str | None,
        *,
        admission_id: str,
        institution_id: str | None,
        kind: str,
    ) -> bool:
        """Only presign objects stored under this admission's own namespace.

        Keys are minted by the admission upload handlers as
        ``admissions/{institution_id}/{admission_id}/{kind}/{uuid}{ext}``.
        Both the shape (schema pattern) and the binding (this helper) are
        enforced: a client cannot supply a foreign tenant's or foreign
        admission's object key and receive a signed GET URL for it.
        """
        if not key or institution_id is None:
            return False
        prefix = f"admissions/{institution_id}/{admission_id}/{kind}/"
        return key.startswith(prefix) and len(key) > len(prefix)

    @staticmethod
    def _coerce_date(value: Any) -> Any:
        """Accept a date, a datetime or an ISO string for date fields."""
        if value is None or isinstance(value, date):
            return value
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            try:
                return date.fromisoformat(value.strip())
            except ValueError:
                return None
        return None

    @staticmethod
    async def _fiscal_key(session: AsyncSession | None = None) -> str:
        """The fiscal year admissions are numbered in.

        The year turns over in the tenant's own fiscal start month, which is
        a setting - not a hardcoded April.
        """
        from app.core.scope import fiscal_year

        start_month = int(await get_setting("fiscal_year_start_month", session=session))
        return fiscal_year(start_month=start_month)

    @staticmethod
    async def _series_scope(session: AsyncSession, campus_id: str | None) -> str:
        """What the admission series is scoped by, per the tenant's setting."""
        from app.core.scope import numbering_scope

        mode = str(await get_setting("numbering_scope", session=session))
        if mode == "campus" and campus_id:
            return numbering_scope(campus_id)
        return "institution"

    @staticmethod
    async def _allocate_application_no(
        session: AsyncSession, *, scope: str, fiscal_key: str, prefix: str
    ) -> str:
        """Take the next application number that is free in this institution.

        Numbering may be scoped per campus while the unique index is
        (institution_id, application_no), so a campus-scoped counter can
        re-issue a number already used under another scope. Skip ahead
        until a free number is found. Soft-deleted rows still occupy their
        number (the index does not filter them), so neither does this check.
        """
        for _ in range(50):
            candidate = await DocumentSeriesService.next_number(
                series_key=APPLICATION_SERIES,
                scope_chain=scope,
                fiscal_key=fiscal_key,
                prefix=prefix,
                session=session,
            )
            existing = (
                await session.execute(
                    scope_select(
                        select(Admission.id).where(Admission.application_no == candidate),
                        Admission,
                    )
                )
            ).scalars().first()
            if existing is None:
                return candidate
        raise AdmissionError("Could not allocate a unique application number. Please retry.")

    @staticmethod
    async def _allocate_admission_no(
        session: AsyncSession, *, scope: str, fiscal_key: str, prefix: str
    ) -> str:
        """Allocate a globally unique admission number for this institution.

        The series may be scoped per campus, but admission numbers must be
        unique across the institution. Skip a counter value already used by
        another campus instead of silently re-issuing it.
        """
        for _ in range(50):
            candidate = await DocumentSeriesService.next_number(
                series_key=ADMISSION_SERIES,
                scope_chain=scope,
                fiscal_key=fiscal_key,
                prefix=prefix,
                session=session,
            )
            existing = (
                await session.execute(
                    scope_select(
                        select(Admission.id).where(Admission.admission_no == candidate),
                        Admission,
                    )
                )
            ).scalars().first()
            if existing is None:
                return candidate
        raise AdmissionError("Could not allocate a unique admission number. Please retry.")

    @staticmethod
    def _serialize(row: Admission) -> dict[str, Any]:
        return {
            "id": row.id,
            "application_no": row.application_no,
            "admission_no": row.admission_no,
            "state": row.state,
            "student_name": row.student_name,
            "first_name": row.first_name,
            "middle_name": row.middle_name,
            "last_name": row.last_name,
            "surname": row.surname,
            "full_name": row.full_name,
            "house_name": row.house_name,
            "admission_date": row.admission_date.isoformat() if row.admission_date else None,
            "branch": row.branch,
            "category": row.category,
            "study_session": row.study_session,
            "date_of_joining": row.date_of_joining.isoformat() if row.date_of_joining else None,
            "student_mobile": row.student_mobile,
            "student_email": row.student_email,
            "performance_contact": row.performance_contact,
            "emergency_contact": row.emergency_contact,
            "contact_emails": row.contact_emails,
            "dob": row.dob.isoformat() if row.dob else None,
            "gender": row.gender,
            "guardian_name": row.guardian_name,
            "guardian_relation": row.guardian_relation,
            "guardian_phone": row.guardian_phone,
            "guardian_phone_verified_at": row.guardian_phone_verified_at.isoformat() if row.guardian_phone_verified_at else None,
            "guardian_phone_verified_by": row.guardian_phone_verified_by,
            "guardian_email": row.guardian_email,
            "previous_school": row.previous_school,
            "previous_class": row.previous_class,
            "previous_percentage": row.previous_percentage,
            "source": row.source,
            "counsellor": row.counsellor,
            "programme_id": row.programme_id,
            "campus_id": row.campus_id,
            "section_id": row.section_id,
            "class_level": row.class_level,
            "roll_number": row.roll_number,
            "batch_year": row.batch_year,
            "academic_year": row.academic_year,
            "admission_type": row.admission_type,
            "quota": row.quota,
            "term_id": row.term_id,
            "fee_structure_id": row.fee_structure_id,
            "student_id": row.student_id,
            "enrolled_at": row.enrolled_at.isoformat() if row.enrolled_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
            "onboarding_attestations": row.onboarding_attestations or {},
        }

    @staticmethod
    def _assert_not_deleted(admission: Admission) -> None:
        """Deleted admissions are display-only tombstones: never editable."""
        if admission.deleted_at is not None:
            raise AdmissionStateError("Admission is deleted and read-only")

    # ------------------------------------------------------------------
    # Stage 0 - enquiry
    # ------------------------------------------------------------------
    @staticmethod
    async def _validate_placement(
        session: AsyncSession,
        data: dict[str, Any],
        *,
        previous_type: str | None = None,
        previous_year: str | None = None,
        previous_quota: str | None = None,
        previous_term: str | None = None,
    ) -> None:
        """Enforce the institution-configured Academic-step choices.

        - ``admission_type`` must be one of the types this institution
          enabled in setup (``admission_types`` setting, archetype-seeded
          until saved). Free text the office used to type is refused.
        - ``academic_year`` must not be back-dated: years earlier than
          the current fiscal year are refused, and when terms exist only
          configured years at/after the current one are offered (the
          earliest configured year becomes the floor when a tenant has
          not configured the current year yet). Enrolment still applies
          the fail-closed configured-year check later.

        Absent values stay allowed here (the public-apply portal sends
        neither); the wizard requires both. On update, unchanged legacy
        values are left alone so old drafts remain editable.
        """
        admission_type = (data.get("admission_type") or "").strip() \
            if isinstance(data.get("admission_type"), str) else data.get("admission_type")
        if admission_type and admission_type != (previous_type or "").strip():
            enabled = await get_setting("admission_types", session=session) or []
            if admission_type not in enabled:
                raise AdmissionError(
                    f"Admission type {admission_type!r} is not offered by this "
                    f"institution. Enabled types: {', '.join(enabled) or 'none'}."
                )

        academic_year = data.get("academic_year")
        if academic_year and academic_year != previous_year:
            from app.core.academic import current_academic_year

            ctx = get_tenant_context()
            institution_id = ctx.tenant_id if ctx is not None else None
            current = await current_academic_year(session, institution_id or "")
            configured = sorted({
                str(y) for y in (
                    await session.execute(
                        scope_select(
                            select(AcademicTerm.academic_year).distinct(),
                            AcademicTerm,
                        )
                    )
                ).scalars().all()
                if y
            })
            allowed = [y for y in configured if y >= current]
            floor = allowed[0] if allowed else (configured[0] if configured else current)
            if str(academic_year) < floor:
                raise AdmissionError(
                    f"Academic year {academic_year!r} is in the past for this "
                    f"institution. Admissions can only be taken for "
                    f"{floor} onwards."
                )

        quota = (data.get("quota") or "").strip() \
            if isinstance(data.get("quota"), str) else data.get("quota")
        if quota and quota != (previous_quota or "").strip():
            enabled = await get_setting("admission_quotas", session=session) or []
            if quota not in enabled:
                raise AdmissionError(
                    f"Quota {quota!r} is not configured by this institution. "
                    f"Enabled quotas: {', '.join(enabled) or 'none'}."
                )

        term_id = data.get("term_id")
        if term_id and term_id != previous_term:
            term = (
                await session.execute(
                    scope_select(
                        select(AcademicTerm).where(AcademicTerm.id == term_id),
                        AcademicTerm,
                    )
                )
            ).scalar_one_or_none()
            if term is None:
                raise AdmissionError(f"Unknown academic term {term_id!r} for this institution")
            if academic_year and term.academic_year != str(academic_year):
                raise AdmissionError(
                    f"Term {term_id!r} belongs to {term.academic_year}, "
                    f"not academic year {academic_year}"
                )

        structure_id = data.get("fee_structure_id")
        service = data.get("category")
        if structure_id and service:
            from app.models.fee import FeeStructure

            structure = (
                await session.execute(
                    scope_select(
                        select(FeeStructure).where(FeeStructure.id == structure_id),
                        FeeStructure,
                    )
                )
            ).scalar_one_or_none()
            if structure is None:
                raise AdmissionError(f"Unknown fee structure {structure_id!r} for this institution")
            if structure.service and structure.service != service:
                raise AdmissionError(
                    f"Fee structure {structure.code!r} is for service "
                    f"{structure.service!r}, not {service!r}"
                )

    @staticmethod
    async def create_enquiry(
        data: dict[str, Any],
        *,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Record an enquiry and open the admission workflow."""
        if session is not None:
            return await AdmissionService._create_enquiry_in(
                session, data, created_by=created_by
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await AdmissionService._create_enquiry_in(
                own, data, created_by=created_by
            )
            await own.commit()
            return result

    @staticmethod
    async def _create_enquiry_in(
        session: AsyncSession,
        data: dict[str, Any],
        *,
        created_by: str | None,
    ) -> dict[str, Any]:
        name = (data.get("student_name") or "").strip()
        if not name:
            raise AdmissionError("student_name is required")

        campus_id = data.get("campus_id")
        if campus_id:
            # The wizard's Campus ID is free text; an unknown value would
            # otherwise reach the composite campus FK as a raw 500 (and
            # seed a junk per-campus numbering scope). Reject it readably.
            campus = (
                await session.execute(
                    scope_select(select(Campus).where(Campus.id == campus_id), Campus)
                )
            ).scalar_one_or_none()
            if campus is None:
                raise AdmissionError(
                    f"Unknown campus {campus_id!r} for this institution. "
                    "Leave Campus ID blank or use a campus of this school."
                )

        await AdmissionService._validate_placement(session, data)

        fiscal = await AdmissionService._fiscal_key(session)
        scope = await AdmissionService._series_scope(session, campus_id)
        prefix = str(
            await get_setting("application_number_prefix", session=session) or "APP"
        )

        # The number is taken inside the same transaction as the row, so a
        # rollback returns it to the series and the sequence stays gapless.
        application_no = await AdmissionService._allocate_application_no(
            session, scope=scope, fiscal_key=fiscal, prefix=prefix,
        )

        class_level = data.get("class_level")
        if not class_level and data.get("section_id"):
            from app.models.department import Section

            class_level = await session.scalar(
                scope_select(
                    select(Section.class_level).where(Section.id == data["section_id"]),
                    Section,
                )
            )

        admission = Admission(
            application_no=application_no,
            state="draft",
            workflow_code=WORKFLOW_CODE,
            student_name=name,
            first_name=data.get("first_name"),
            middle_name=data.get("middle_name"),
            last_name=data.get("last_name"),
            surname=data.get("surname"),
            full_name=data.get("full_name"),
            house_name=data.get("house_name"),
            admission_date=AdmissionService._coerce_date(data.get("admission_date")),
            branch=data.get("branch"),
            category=data.get("category"),
            study_session=data.get("study_session"),
            date_of_joining=AdmissionService._coerce_date(data.get("date_of_joining")),
            student_mobile=data.get("student_mobile"),
            student_email=data.get("student_email"),
            performance_contact=data.get("performance_contact"),
            emergency_contact=data.get("emergency_contact"),
            contact_emails=data.get("contact_emails"),
            dob=AdmissionService._coerce_date(data.get("dob")),
            gender=data.get("gender"),
            blood_group=data.get("blood_group"),
            address=data.get("address"),
            city=data.get("city"),
            state_name=data.get("state_name"),
            pincode=data.get("pincode"),
            photo_url=data.get("photo_url"),
            guardian_name=data.get("guardian_name"),
            guardian_relation=data.get("guardian_relation"),
            guardian_phone=data.get("guardian_phone"),
            guardian_email=data.get("guardian_email"),
            guardian_occupation=data.get("guardian_occupation"),
            previous_school=data.get("previous_school"),
            previous_class=data.get("previous_class"),
            previous_board=data.get("previous_board"),
            previous_percentage=data.get("previous_percentage"),
            previous_year=data.get("previous_year"),
            allergies=data.get("allergies"),
            chronic_conditions=data.get("chronic_conditions"),
            medication=data.get("medication"),
            medical_notes=data.get("medical_notes"),
            source=data.get("source"),
            campaign=data.get("campaign"),
            counsellor=data.get("counsellor"),
            enquiry_fee=data.get("enquiry_fee"),
            remarks=data.get("remarks"),
            programme_id=data.get("programme_id"),
            campus_id=campus_id,
            section_id=data.get("section_id"),
            class_level=class_level,
            batch_year=data.get("batch_year"),
            academic_year=data.get("academic_year"),
            batch_id=data.get("batch_id"),
            admission_type=data.get("admission_type"),
            quota=data.get("quota"),
            term_id=data.get("term_id"),
            fee_structure_id=data.get("fee_structure_id"),
            created_by=created_by,
        )
        stamp_instance(admission)
        session.add(admission)
        await session.flush()

        # The verified-OTP claim is deferred until after the legacy mirrors
        # below: a nested-guardians-only payload carries its phone only in
        # the mirror, so claiming before mirrors would never stamp it.

        # Restored from cbbe94dc: bind uploaded artifacts inside the same
        # transaction. An ArtifactServiceError must abort the enquiry, not
        # leave a half-created admission behind.
        attachment_ids = data.get("attachment_ids") or []
        if attachment_ids:
            from app.services.storage.artifact_service import (
                ArtifactService,
                ArtifactServiceError,
            )

            try:
                await ArtifactService.bind(
                    session,
                    artifact_ids=list(attachment_ids),
                    entity_type="admission",
                    entity_id=str(admission.id),
                    actor_id=created_by or "",
                )
            except ArtifactServiceError as exc:
                raise AdmissionError(exc.message) from exc

        instance = await WorkflowEngine.start(
            workflow_code=WORKFLOW_CODE,
            entity_type="admission",
            entity_id=admission.id,
            payload={
                "application_no": admission.application_no,
                "student_name": admission.student_name,
            },
            created_by=created_by,
            session=session,
        )
        admission.workflow_instance_id = instance["id"]
        await session.flush()

        await AdmissionService._sync_guardians(session, admission.id, data.get("guardians"), admission.institution_id)
        await AdmissionService._sync_addresses(session, admission.id, data.get("addresses"), admission.institution_id)
        await AdmissionService._sync_contacts(session, admission.id, data.get("contacts"), admission.institution_id)
        await AdmissionService._sync_additional_info(session, admission.id, data.get("additional_info"), admission.institution_id)
        await AdmissionService._sync_medical(session, admission, data, admission.institution_id)
        await AdmissionService._sync_office_use(session, admission, data.get("office_use"), admission.institution_id)
        await AdmissionService._sync_documents(session, admission.id, data.get("documents"), admission.institution_id)
        await AdmissionService._sync_family_photos(session, admission.id, data.get("family_photos"), admission.institution_id)
        await AdmissionService._sync_siblings(session, admission.id, data.get("siblings"), admission.institution_id)
        await AdmissionService._sync_notes(session, admission.id, data.get("notes"), admission.institution_id, recorded_by=created_by)
        AdmissionService._populate_legacy_mirrors(admission, data)

        # Claim a verified guardian-phone OTP (single-use) for this admission,
        # now that the flat guardian phone is final (flat or nested mirror).
        if admission.guardian_phone and await consume_verified_phone(
            session, phone=admission.guardian_phone
        ):
            admission.guardian_phone_verified_at = utc_now()
            admission.guardian_phone_verified_by = created_by
            logger.info(
                "guardian phone verified stamp consumed: %s (%s)",
                admission.application_no, admission.id,
            )
        await session.flush()

        logger.info(
            "admission enquiry created: %s (%s)", admission.application_no, admission.id
        )
        out = AdmissionService._serialize(admission)
        out["workflow_instance_id"] = admission.workflow_instance_id
        return out

    # ------------------------------------------------------------------
    # Update (draft edit)
    # ------------------------------------------------------------------
    @staticmethod
    async def edit_existing(
        admission_id: str,
        data: dict[str, Any],
        *,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Full administrative edit of an admission in any workflow state."""
        factory = get_session_factory()
        async with factory() as session:
            await AdmissionService._update_enquiry_in(
                session,
                admission_id,
                data,
                actor_id=actor_id,
                allow_any_state=True,
                allow_locked_identity=True,
            )
            await session.commit()
        async with factory() as session:
            out = await AdmissionService.get(session, admission_id)
            if out is None:
                raise AdmissionNotFoundError(f"No admission {admission_id!r}")
            return out

    @staticmethod
    async def update_enquiry(
        admission_id: str,
        data: dict[str, Any],
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await AdmissionService._update_enquiry_in(
                session, admission_id, data, actor_id=actor_id
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await AdmissionService._update_enquiry_in(
                own, admission_id, data, actor_id=actor_id
            )
            await own.commit()
            return result

    @staticmethod
    async def _assert_admission_locks(
        session: AsyncSession,
        admission: Admission,
        data: dict[str, Any],
    ) -> None:
        """Refuse changes to areas the institution admin marked read-only."""
        locks = await get_setting("admission_edit_locks", session=session)
        if not isinstance(locks, dict):
            return
        active = [k for k, locked in locks.items() if locked is True and k in ADMISSION_LOCK_FIELDS]
        if not active:
            return
        current = await AdmissionService.get(session, admission.id) or {}
        for area in active:
            changed = _locked_area_changes(area, data, current)
            if changed:
                raise AdmissionStateError(
                    f"{area.replace('_', ' ').capitalize()} is locked and cannot be edited: "
                    + ", ".join(changed)
                )

    @staticmethod
    async def _update_enquiry_in(
        session: AsyncSession,
        admission_id: str,
        data: dict[str, Any],
        *,
        actor_id: str | None,
        allow_any_state: bool = False,
        allow_locked_identity: bool = False,
    ) -> dict[str, Any]:
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        AdmissionService._assert_not_deleted(admission)
        await AdmissionService._assert_admission_locks(session, admission, data)
        if (
            allow_any_state
            and "application_no" in data
            and data.get("application_no") != admission.application_no
        ):
            raise AdmissionError("Application number cannot be changed")
        old_fee_programme = admission.programme_id
        old_fee_campus = admission.campus_id
        old_fee_year = admission.academic_year
        old_fee_category = admission.category
        old_fee_structure_id = admission.fee_structure_id
        old_office = None
        if allow_any_state:
            old_office = (
                await session.execute(
                    scope_select(
                        select(StudentOfficeUse).where(
                            StudentOfficeUse.admission_id == admission.id,
                            StudentOfficeUse.deleted_at.is_(None),
                        ),
                        StudentOfficeUse,
                    )
                )
            ).scalar_one_or_none()
        old_hostel = bool(old_office.hostel_allotted) if old_office is not None else False
        old_transport = bool(old_office.transport_allotted) if old_office is not None else False
        previous_guardian_phone = admission.guardian_phone
        # Verified-identity lock: once the guardian phone is OTP-verified,
        # the student/guardian identity block is the onboarding source of
        # truth (and the fee-collection contact) and cannot be edited.
        # The phone itself may change only after the new number is verified.
        if admission.guardian_phone_verified_at is not None and not allow_locked_identity:
            locked_current = {
                "student_name": admission.student_name,
                "first_name": admission.first_name,
                "middle_name": admission.middle_name,
                "last_name": admission.last_name,
                "surname": admission.surname,
                "gender": admission.gender,
                "blood_group": admission.blood_group,
                "guardian_name": admission.guardian_name,
                "guardian_relation": admission.guardian_relation,
                "guardian_occupation": admission.guardian_occupation,
                "guardian_email": admission.guardian_email,
            }
            conditional_fields = {"first_name", "middle_name", "last_name", "surname"}
            changed = [
                field
                for field, current in locked_current.items()
                if data.get(field) != current and (field not in conditional_fields or field in data)
            ]
            if "dob" in data and AdmissionService._coerce_date(data.get("dob")) != admission.dob:
                changed.append("dob")
            if changed:
                raise AdmissionStateError(
                    "Verified student/guardian details are locked and cannot be changed: "
                    + ", ".join(changed)
                )
            if data.get("guardian_phone") != admission.guardian_phone and not await GuardianOtpService.has_verified_phone(
                session, phone=data.get("guardian_phone") or ""
            ):
                raise AdmissionStateError(
                    "Verify the new guardian phone number before changing it"
                )
        if admission.state not in ("draft", "registered") and not allow_any_state:
            raise AdmissionStateError(
                f"Cannot edit an admission in state {admission.state!r}"
            )

        name = (data.get("student_name") or "").strip()
        if not name:
            raise AdmissionError("student_name is required")

        if allow_any_state:
            if "admission_no" in data:
                raw = data.get("admission_no")
                cleaned = raw.strip().upper() if isinstance(raw, str) else ""
                if not cleaned:
                    if admission.state == "student":
                        raise AdmissionError("Admission number is required for an enrolled student")
                    admission.admission_no = None
                else:
                    if not re.fullmatch(r"[A-Z0-9][A-Z0-9\-/]{0,39}", cleaned):
                        raise AdmissionError(
                            "Admission number must be 1-40 letters, digits, '-' or '/'"
                        )
                    clash = await session.scalar(
                        select(Admission.id).where(
                            Admission.institution_id == admission.institution_id,
                            Admission.admission_no == cleaned,
                            Admission.id != admission.id,
                            Admission.deleted_at.is_(None),
                        )
                    )
                    if clash is not None:
                        raise AdmissionError(f"Admission number {cleaned!r} is already in use")
                    admission.admission_no = cleaned
            if "roll_number" in data:
                raw = data.get("roll_number")
                cleaned = raw.strip() if isinstance(raw, str) else ""
                if not cleaned:
                    if admission.state == "student" or admission.student_id:
                        raise AdmissionError("Roll number is required for an enrolled student")
                    admission.roll_number = None
                else:
                    admission.roll_number = cleaned

        placement_data = data
        if allow_any_state:
            office_data = data.get("office_use") if isinstance(data.get("office_use"), dict) else {}
            hostel_flag = (
                bool(office_data.get("hostel_allotted"))
                if "hostel_allotted" in office_data
                else old_hostel
            )
            transport_flag = (
                bool(office_data.get("transport_allotted"))
                if "transport_allotted" in office_data
                else old_transport
            )
            placement_service = AdmissionService._fee_service_key(
                data.get("category"), hostel_flag, transport_flag
            )
            if placement_service:
                placement_data = {**data, "category": placement_service}
        await AdmissionService._validate_placement(
            session,
            placement_data,
            previous_type=admission.admission_type,
            previous_year=admission.academic_year,
            previous_quota=admission.quota,
            previous_term=admission.term_id,
        )

        admission.student_name = name
        if "first_name" in data:
            admission.first_name = data.get("first_name")
        if "middle_name" in data:
            admission.middle_name = data.get("middle_name")
        if "last_name" in data:
            admission.last_name = data.get("last_name")
        if "surname" in data:
            admission.surname = data.get("surname")
        if "full_name" in data:
            admission.full_name = data.get("full_name")
        if "house_name" in data:
            admission.house_name = data.get("house_name")
        if "admission_date" in data:
            admission.admission_date = AdmissionService._coerce_date(data.get("admission_date"))
        if "branch" in data:
            admission.branch = data.get("branch")
        if "category" in data:
            admission.category = data.get("category")
        if "study_session" in data:
            admission.study_session = data.get("study_session")
        if "date_of_joining" in data:
            admission.date_of_joining = AdmissionService._coerce_date(data.get("date_of_joining"))
        if "student_mobile" in data:
            admission.student_mobile = data.get("student_mobile")
        if "student_email" in data:
            admission.student_email = data.get("student_email")
        if "performance_contact" in data:
            admission.performance_contact = data.get("performance_contact")
        if "emergency_contact" in data:
            admission.emergency_contact = data.get("emergency_contact")
        if "contact_emails" in data:
            admission.contact_emails = data.get("contact_emails")
        admission.dob = AdmissionService._coerce_date(data.get("dob"))
        admission.gender = data.get("gender")
        admission.blood_group = data.get("blood_group")
        admission.address = data.get("address")
        admission.city = data.get("city")
        admission.state_name = data.get("state_name")
        admission.pincode = data.get("pincode")
        admission.guardian_name = data.get("guardian_name")
        admission.guardian_relation = data.get("guardian_relation")
        admission.guardian_phone = data.get("guardian_phone")
        admission.guardian_email = data.get("guardian_email")
        admission.guardian_occupation = data.get("guardian_occupation")
        admission.previous_school = data.get("previous_school")
        admission.previous_class = data.get("previous_class")
        admission.previous_board = data.get("previous_board")
        admission.previous_percentage = data.get("previous_percentage")
        admission.previous_year = data.get("previous_year")
        admission.allergies = data.get("allergies")
        admission.chronic_conditions = data.get("chronic_conditions")
        admission.medication = data.get("medication")
        admission.medical_notes = data.get("medical_notes")
        admission.source = data.get("source")
        admission.campaign = data.get("campaign")
        admission.counsellor = data.get("counsellor")
        admission.enquiry_fee = data.get("enquiry_fee")
        admission.remarks = data.get("remarks")
        admission.programme_id = data.get("programme_id")
        admission.campus_id = data.get("campus_id")
        admission.section_id = data.get("section_id")
        admission.batch_year = data.get("batch_year")
        admission.academic_year = data.get("academic_year")
        admission.batch_id = data.get("batch_id")
        admission.admission_type = data.get("admission_type")
        admission.quota = data.get("quota")
        admission.term_id = data.get("term_id")

        # Verified-stamp re-evaluation is deferred until after the legacy
        # mirrors below, which may still finalise the guardian phone.
        await AdmissionService._sync_guardians(session, admission.id, data.get("guardians"), admission.institution_id)
        await AdmissionService._sync_addresses(session, admission.id, data.get("addresses"), admission.institution_id)
        await AdmissionService._sync_contacts(session, admission.id, data.get("contacts"), admission.institution_id)
        await AdmissionService._sync_additional_info(session, admission.id, data.get("additional_info"), admission.institution_id)
        await AdmissionService._sync_medical(session, admission, data, admission.institution_id)
        await AdmissionService._sync_office_use(session, admission, data.get("office_use"), admission.institution_id)
        await AdmissionService._sync_documents(session, admission.id, data.get("documents"), admission.institution_id)
        await AdmissionService._sync_family_photos(session, admission.id, data.get("family_photos"), admission.institution_id)
        await AdmissionService._sync_siblings(session, admission.id, data.get("siblings"), admission.institution_id)
        await AdmissionService._sync_notes(session, admission.id, data.get("notes"), admission.institution_id, recorded_by=actor_id)
        AdmissionService._populate_legacy_mirrors(admission, data)

        if allow_any_state and admission.student_id:
            from app.models.student_profile import StudentProfile

            profile = (
                await session.execute(
                    scope_select(
                        select(StudentProfile).where(StudentProfile.user_id == admission.student_id),
                        StudentProfile,
                    )
                )
            ).scalar_one_or_none()
            if profile is not None:
                if admission.roll_number:
                    clash = await session.scalar(
                        select(StudentProfile.user_id).where(
                            StudentProfile.roll_number == admission.roll_number,
                            StudentProfile.user_id != admission.student_id,
                        )
                    )
                    if clash is not None:
                        raise AdmissionError(f"Roll number {admission.roll_number!r} is already in use")
                    profile.roll_number = admission.roll_number
                profile.class_level = admission.class_level
                profile.section_id = admission.section_id
                profile.program_id = admission.programme_id
                profile.admission_type = admission.admission_type
                profile.category = admission.category
                if admission.programme_id:
                    program = (
                        await session.execute(
                            scope_select(
                                select(Program).where(Program.id == admission.programme_id),
                                Program,
                            )
                        )
                    ).scalar_one_or_none()
                    if program is not None:
                        profile.department_id = program.department_id
                profile.updated_at = utc_now()
            student_user = await session.get(User, admission.student_id)
            if student_user is not None and admission.student_name:
                student_user.name = admission.student_name

        if allow_any_state:
            await AdmissionService._sync_admin_fee_change(
                session,
                admission,
                old_programme_id=old_fee_programme,
                old_campus_id=old_fee_campus,
                old_academic_year=old_fee_year,
                old_category=old_fee_category,
                old_fee_structure_id=old_fee_structure_id,
                old_hostel=old_hostel,
                old_transport=old_transport,
                fee_structure_key_present="fee_structure_id" in data,
                requested_fee_structure_id=data.get("fee_structure_id"),
                actor_id=actor_id,
            )

        # A changed guardian phone loses its verified stamp until the new
        # number is verified (and consumed) again.
        if admission.guardian_phone != previous_guardian_phone:
            admission.guardian_phone_verified_at = None
            admission.guardian_phone_verified_by = None
            if admission.guardian_phone and await consume_verified_phone(
                session, phone=admission.guardian_phone
            ):
                admission.guardian_phone_verified_at = utc_now()
                admission.guardian_phone_verified_by = actor_id
        await session.flush()
        logger.info("admission enquiry updated: %s (%s)", admission.application_no, admission.id)
        return AdmissionService._serialize(admission)

    @staticmethod
    def _fee_service_key(
        category: str | None,
        hostel_allotted: bool,
        transport_allotted: bool,
    ) -> str | None:
        """Fee service context: transport / hostel facilities outrank the label."""
        if transport_allotted:
            return "Transport"
        if hostel_allotted:
            return "Residential"
        value = (category or "").strip()
        return value or None

    @staticmethod
    async def _sync_admin_fee_change(
        session: AsyncSession,
        admission: Admission,
        *,
        old_programme_id: str | None,
        old_campus_id: str | None,
        old_academic_year: str | None,
        old_category: str | None,
        old_fee_structure_id: str | None,
        old_hostel: bool,
        old_transport: bool,
        fee_structure_key_present: bool,
        requested_fee_structure_id: str | None,
        actor_id: str | None,
    ) -> None:
        """Recalculate the student's fee structure/agreement after an admin edit.

        Changing course / year / campus / student type (hostel / transport) or
        choosing another fee structure replaces the active agreement so the
        ledger always reflects the new context.
        """
        from app.models.fee import FeeStructure
        from app.services.fee_service import FeeError, FeeService

        office = (
            await session.execute(
                scope_select(
                    select(StudentOfficeUse).where(
                        StudentOfficeUse.admission_id == admission.id,
                        StudentOfficeUse.deleted_at.is_(None),
                    ),
                    StudentOfficeUse,
                )
            )
        ).scalar_one_or_none()
        new_hostel = bool(office.hostel_allotted) if office is not None else False
        new_transport = bool(office.transport_allotted) if office is not None else False
        new_service = AdmissionService._fee_service_key(admission.category, new_hostel, new_transport)
        old_service = AdmissionService._fee_service_key(old_category, old_hostel, old_transport)

        context_changed = (
            admission.programme_id != old_programme_id
            or admission.campus_id != old_campus_id
            or admission.academic_year != old_academic_year
            or new_service != old_service
            or new_hostel != old_hostel
            or new_transport != old_transport
        )
        explicit_requested = bool(
            fee_structure_key_present and requested_fee_structure_id != old_fee_structure_id
        )
        if not context_changed and not explicit_requested:
            return

        if explicit_requested and not requested_fee_structure_id and not context_changed:
            if admission.student_id:
                raise AdmissionError("Fee structure is required for an enrolled student")
            admission.fee_structure_id = None
            admission.fee_selected_at = None
            return

        target: FeeStructure | None = None
        if explicit_requested and requested_fee_structure_id:
            target = (
                await session.execute(
                    scope_select(
                        select(FeeStructure).where(
                            or_(
                                FeeStructure.id == requested_fee_structure_id,
                                FeeStructure.code == requested_fee_structure_id,
                            ),
                            FeeStructure.is_active.is_(True),
                        ),
                        FeeStructure,
                    )
                )
            ).scalar_one_or_none()
            if target is None:
                raise AdmissionError(
                    f"Unknown or inactive fee structure {requested_fee_structure_id!r}"
                )
            if not FeeService.structure_fits_context(
                target,
                programme_id=admission.programme_id,
                campus_id=admission.campus_id,
                academic_year=admission.academic_year,
                service=new_service,
            ):
                raise AdmissionError(
                    f"Fee structure {target.code!r} does not match the selected course, year, campus or student type."
                )
        else:
            target = await FeeService.resolve_structure_for_context(
                session,
                programme_id=admission.programme_id,
                campus_id=admission.campus_id,
                academic_year=admission.academic_year,
                service=new_service,
            )
            if target is None:
                bits = ", ".join(
                    part
                    for part in (
                        f"course={admission.programme_id}" if admission.programme_id else None,
                        f"class={admission.class_level}" if admission.class_level else None,
                        f"year={admission.academic_year}" if admission.academic_year else None,
                        f"campus={admission.campus_id}" if admission.campus_id else None,
                        f"student type={new_service}" if new_service else None,
                    )
                    if part
                )
                raise AdmissionError(
                    "No fee structure matches the new admission context"
                    + (f" ({bits})" if bits else "")
                    + ". Create or select a matching fee structure first."
                )

        if target is None:
            return

        admission.fee_structure_id = target.id
        if admission.fee_selected_at is not None or admission.state in (
            "fee_agreed",
            "fee_selected",
            "approved",
        ):
            admission.fee_selected_at = utc_now()

        if admission.student_id:
            try:
                await FeeService.replace_agreement_for_student(
                    session,
                    student_id=admission.student_id,
                    admission_id=admission.id,
                    structure=target,
                    academic_year=admission.academic_year,
                    agreed_by=actor_id,
                )
            except FeeError as exc:
                raise AdmissionError(str(exc)) from exc

    @staticmethod
    async def customize(
        admission_id: str,
        data: dict[str, Any],
        *,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Administrative customization of an existing admission.

        Unlike ``update_enquiry`` this works for enrolled students and keeps
        the StudentProfile, admission mirror and facility flags in step.
        """
        from app.models.department import Program
        from app.models.student_profile import StudentProfile

        def _clean(value: Any) -> Any:
            if isinstance(value, str):
                stripped = value.strip()
                return stripped or None
            return value

        factory = get_session_factory()
        async with factory() as session:
            admission = (
                await session.execute(
                    scope_select(select(Admission).where(Admission.id == admission_id), Admission)
                )
            ).scalar_one_or_none()
            if admission is None:
                raise AdmissionNotFoundError(f"No admission {admission_id!r}")
            AdmissionService._assert_not_deleted(admission)
            await AdmissionService._assert_admission_locks(session, admission, data)

            old_admission_no = admission.admission_no
            old_roll_number = admission.roll_number
            prev = {
                "admission_type": admission.admission_type,
                "academic_year": admission.academic_year,
                "quota": admission.quota,
                "term_id": admission.term_id,
                "category": admission.category,
                "programme_id": admission.programme_id,
                "campus_id": admission.campus_id,
                "fee_structure_id": admission.fee_structure_id,
            }
            old_office = (
                await session.execute(
                    scope_select(
                        select(StudentOfficeUse).where(
                            StudentOfficeUse.admission_id == admission.id,
                            StudentOfficeUse.deleted_at.is_(None),
                        ),
                        StudentOfficeUse,
                    )
                )
            ).scalar_one_or_none()
            old_hostel = bool(old_office.hostel_allotted) if old_office is not None else False
            old_transport = bool(old_office.transport_allotted) if old_office is not None else False

            if "admission_no" in data:
                raw = data.get("admission_no")
                cleaned = raw.strip().upper() if isinstance(raw, str) else ""
                if not cleaned:
                    if admission.state == "student":
                        raise AdmissionError("Admission number is required for an enrolled student")
                    admission.admission_no = None
                else:
                    if not re.fullmatch(r"[A-Z0-9][A-Z0-9\-/]{0,39}", cleaned):
                        raise AdmissionError(
                            "Admission number must be 1-40 letters, digits, '-' or '/'"
                        )
                    clash = await session.scalar(
                        select(Admission.id).where(
                            Admission.institution_id == admission.institution_id,
                            Admission.admission_no == cleaned,
                            Admission.id != admission.id,
                            Admission.deleted_at.is_(None),
                        )
                    )
                    if clash is not None:
                        raise AdmissionError(f"Admission number {cleaned!r} is already in use")
                    admission.admission_no = cleaned

            if "roll_number" in data:
                raw = data.get("roll_number")
                cleaned = raw.strip() if isinstance(raw, str) else ""
                if not cleaned:
                    if admission.state == "student" or admission.student_id:
                        raise AdmissionError("Roll number is required for an enrolled student")
                    admission.roll_number = None
                else:
                    admission.roll_number = cleaned
            elif (
                admission.student_id
                and "admission_no" in data
                and admission.admission_no
                and (old_roll_number == old_admission_no or old_roll_number is None)
            ):
                # Keep the roll number following the admission number when the
                # two were in sync before the change.
                admission.roll_number = admission.admission_no

            for field in (
                "academic_year",
                "class_level",
                "programme_id",
                "section_id",
                "term_id",
                "campus_id",
                "admission_type",
                "category",
                "quota",
                "branch",
                "study_session",
                "fee_structure_id",
            ):
                if field in data:
                    setattr(admission, field, _clean(data.get(field)))
            if "batch_year" in data:
                admission.batch_year = data.get("batch_year")
            if "admission_date" in data:
                admission.admission_date = AdmissionService._coerce_date(data.get("admission_date"))
            if "date_of_joining" in data:
                admission.date_of_joining = AdmissionService._coerce_date(data.get("date_of_joining"))

            if admission.campus_id:
                campus = (
                    await session.execute(
                        scope_select(select(Campus).where(Campus.id == admission.campus_id), Campus)
                    )
                ).scalar_one_or_none()
                if campus is None:
                    raise AdmissionError(f"Unknown campus {admission.campus_id!r} for this institution")

            section = None
            if admission.section_id:
                section = (
                    await session.execute(
                        scope_select(select(Section).where(Section.id == admission.section_id), Section)
                    )
                ).scalar_one_or_none()
                if section is None:
                    raise AdmissionError(f"Unknown section {admission.section_id!r} for this institution")
                if admission.academic_year and section.academic_year and section.academic_year != admission.academic_year:
                    raise AdmissionError(
                        f"Section {section.name!r} belongs to academic year {section.academic_year}, not {admission.academic_year}"
                    )
                if admission.class_level and section.class_level and section.class_level != admission.class_level:
                    raise AdmissionError(
                        f"Section {section.name!r} is for class {section.class_level}, not {admission.class_level}"
                    )
                if admission.programme_id and section.program_id and section.program_id != admission.programme_id:
                    raise AdmissionError(f"Section {section.name!r} belongs to a different programme")
                admission.academic_year = admission.academic_year or section.academic_year
                admission.class_level = admission.class_level or section.class_level
                admission.programme_id = admission.programme_id or section.program_id

            program = None
            if admission.programme_id:
                program = (
                    await session.execute(
                        scope_select(select(Program).where(Program.id == admission.programme_id), Program)
                    )
                ).scalar_one_or_none()
                if program is None:
                    raise AdmissionError(f"Unknown programme {admission.programme_id!r} for this institution")

            office_data = data.get("office_use") if isinstance(data.get("office_use"), dict) else {}
            hostel_flag = (
                bool(office_data.get("hostel_allotted"))
                if "hostel_allotted" in office_data
                else old_hostel
            )
            transport_flag = (
                bool(office_data.get("transport_allotted"))
                if "transport_allotted" in office_data
                else old_transport
            )
            placement_service = AdmissionService._fee_service_key(
                admission.category, hostel_flag, transport_flag
            )
            await AdmissionService._validate_placement(
                session,
                {
                    "admission_type": admission.admission_type,
                    "academic_year": admission.academic_year,
                    "quota": admission.quota,
                    "term_id": admission.term_id,
                    "fee_structure_id": admission.fee_structure_id,
                    "category": placement_service or admission.category,
                },
                previous_type=prev["admission_type"],
                previous_year=prev["academic_year"],
                previous_quota=prev["quota"],
                previous_term=prev["term_id"],
            )

            if admission.category and admission.category != prev["category"]:
                enabled_services = await get_setting("admission_services", session=session) or []
                if enabled_services and admission.category not in enabled_services:
                    raise AdmissionError(
                        f"Admission service {admission.category!r} is not offered by this institution. "
                        f"Enabled services: {', '.join(enabled_services) or 'none'}."
                    )

            if admission.term_id:
                term = (
                    await session.execute(
                        scope_select(select(AcademicTerm).where(AcademicTerm.id == admission.term_id), AcademicTerm)
                    )
                ).scalar_one_or_none()
                if term is None:
                    raise AdmissionError(f"Unknown academic term {admission.term_id!r}")
                if admission.academic_year and term.academic_year != admission.academic_year:
                    raise AdmissionError(
                        f"Term {admission.term_id!r} belongs to {term.academic_year}, not academic year {admission.academic_year}"
                    )

            office_payload = data.get("office_use")
            if isinstance(office_payload, dict):
                office = (
                    await session.execute(
                        scope_select(
                            select(StudentOfficeUse).where(
                                StudentOfficeUse.admission_id == admission.id,
                                StudentOfficeUse.deleted_at.is_(None),
                            ),
                            StudentOfficeUse,
                        )
                    )
                ).scalar_one_or_none()
                if office is None:
                    office = StudentOfficeUse(
                        admission_id=admission.id,
                        institution_id=admission.institution_id,
                        student_id=admission.student_id,
                    )
                    session.add(office)
                if office_payload.get("hostel_allotted") is not None:
                    office.hostel_allotted = bool(office_payload.get("hostel_allotted"))
                if office_payload.get("transport_allotted") is not None:
                    office.transport_allotted = bool(office_payload.get("transport_allotted"))
                if "bus_route" in office_payload:
                    office.bus_route = _clean(office_payload.get("bus_route"))
                if "stage" in office_payload:
                    office.stage = _clean(office_payload.get("stage"))
                if admission.student_id:
                    office.student_id = admission.student_id
                office.updated_at = utc_now()

            if admission.student_id:
                profile = (
                    await session.execute(
                        scope_select(
                            select(StudentProfile).where(StudentProfile.user_id == admission.student_id),
                            StudentProfile,
                        )
                    )
                ).scalar_one_or_none()
                if profile is None:
                    raise AdmissionError("Student profile not found for this admission")
                if admission.roll_number:
                    clash = await session.scalar(
                        select(StudentProfile.user_id).where(
                            StudentProfile.roll_number == admission.roll_number,
                            StudentProfile.user_id != admission.student_id,
                        )
                    )
                    if clash is not None:
                        raise AdmissionError(f"Roll number {admission.roll_number!r} is already in use")
                    profile.roll_number = admission.roll_number
                profile.class_level = admission.class_level
                profile.section_id = admission.section_id
                profile.program_id = admission.programme_id
                profile.admission_type = admission.admission_type
                profile.category = admission.category
                if program is not None:
                    profile.department_id = program.department_id
                elif "programme_id" in data and admission.programme_id is None:
                    profile.department_id = None
                profile.updated_at = utc_now()

            await AdmissionService._sync_admin_fee_change(
                session,
                admission,
                old_programme_id=prev["programme_id"],
                old_campus_id=prev["campus_id"],
                old_academic_year=prev["academic_year"],
                old_category=prev["category"],
                old_fee_structure_id=prev["fee_structure_id"],
                old_hostel=old_hostel,
                old_transport=old_transport,
                fee_structure_key_present="fee_structure_id" in data,
                requested_fee_structure_id=data.get("fee_structure_id"),
                actor_id=actor_id,
            )

            await session.commit()
            logger.info(
                "admission customized: %s (%s) by %s",
                admission.admission_no or admission.application_no,
                admission.id,
                actor_id or "system",
            )

        async with factory() as session:
            out = await AdmissionService.get(session, admission_id)
            if out is None:
                raise AdmissionNotFoundError(f"No admission {admission_id!r}")
            return out

    @staticmethod
    async def subjects_for_context(
        session: AsyncSession,
        *,
        section_id: str | None,
        programme_id: str | None,
    ) -> list[dict[str, Any]]:
        """Subjects derived from the admission's programme / section."""
        from app.models.department import Course, Program

        program_id = programme_id
        if section_id:
            sec = (
                await session.execute(
                    scope_select(select(Section).where(Section.id == section_id), Section)
                )
            ).scalar_one_or_none()
            if sec is not None and not program_id:
                program_id = sec.program_id
        department_id = None
        if program_id:
            prog = (
                await session.execute(
                    scope_select(select(Program).where(Program.id == program_id), Program)
                )
            ).scalar_one_or_none()
            if prog is not None:
                department_id = prog.department_id
        if not department_id:
            return []
        courses = (
            await session.execute(
                scope_select(
                    select(Course).where(Course.department_id == department_id),
                    Course,
                ).order_by(Course.code)
            )
        ).scalars().all()
        return [
            {"code": c.code, "name": c.name, "type": "Compulsory", "credits": c.credits}
            for c in courses
        ]

    @staticmethod
    async def form_options(session: AsyncSession) -> dict[str, Any]:
        """One consolidated options payload for the admission edit screen."""
        from app.core.tenancy.campus_scope import campus_filter_ids
        from app.models.fee import FeeStructure, FeeStructureLine

        sections = (
            await session.execute(
                scope_select(select(Section).order_by(Section.name), Section)
            )
        ).scalars().all()
        campuses = (
            await session.execute(
                scope_select(select(Campus).order_by(Campus.name), Campus)
            )
        ).scalars().all()
        accessible = campus_filter_ids()
        if accessible is not None:
            campuses = [c for c in campuses if c.id in accessible]
        programmes = (
            await session.execute(
                scope_select(select(Program).order_by(Program.name), Program)
            )
        ).scalars().all()
        terms = (
            await session.execute(
                scope_select(
                    select(AcademicTerm).order_by(
                        AcademicTerm.academic_year.desc(), AcademicTerm.name
                    ),
                    AcademicTerm,
                )
            )
        ).scalars().all()
        structures = (
            await session.execute(
                scope_select(
                    select(FeeStructure)
                    .where(FeeStructure.is_active.is_(True))
                    .order_by(FeeStructure.name, FeeStructure.version.desc()),
                    FeeStructure,
                )
            )
        ).scalars().all()
        structure_ids = [s.id for s in structures]
        lines = (
            await session.execute(
                scope_select(
                    select(FeeStructureLine).where(
                        FeeStructureLine.structure_id.in_(structure_ids)
                    ),
                    FeeStructureLine,
                )
            )
        ).scalars().all() if structure_ids else []
        totals: dict[str, float] = {}
        for line in lines:
            totals[line.structure_id] = round(
                totals.get(line.structure_id, 0.0) + float(line.amount or 0), 2
            )

        async def _setting_list(key: str) -> list[str]:
            try:
                raw = await get_setting(key, session=session)
            except Exception:
                return []
            if isinstance(raw, (list, tuple)):
                return [str(v) for v in raw if str(v).strip()]
            return []

        return {
            "sections": [
                {
                    "id": s.id,
                    "name": s.name,
                    "class_level": s.class_level,
                    "program_id": s.program_id,
                    "academic_year": s.academic_year,
                    "term_id": s.term_id,
                }
                for s in sections
            ],
            "campuses": [
                {"id": c.id, "name": c.name, "code": c.code, "is_active": c.is_active}
                for c in campuses
            ],
            "programmes": [
                {"id": p.id, "name": p.name, "code": p.code, "department_id": p.department_id}
                for p in programmes
            ],
            "terms": [
                {
                    "id": t.id,
                    "name": t.name,
                    "academic_year": t.academic_year,
                    "semester": t.semester,
                    "status": t.status,
                }
                for t in terms
            ],
            "fee_structures": [
                {
                    "id": s.id,
                    "name": s.name,
                    "code": s.code,
                    "programme_id": s.programme_id,
                    "campus_id": s.campus_id,
                    "service": s.service,
                    "academic_year": s.academic_year,
                    "total": totals.get(s.id, 0.0),
                    "version": s.version,
                }
                for s in structures
            ],
            "settings": {
                "admission_services": await _setting_list("admission_services"),
                "admission_types": await _setting_list("admission_types"),
                "admission_quotas": await _setting_list("admission_quotas"),
                "class_levels": await _setting_list("class_levels"),
                "admission_edit_locks": await get_setting("admission_edit_locks", session=session) or {},
            },
        }

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    @staticmethod
    async def get(session: AsyncSession, admission_id: str) -> dict[str, Any] | None:
        row = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        out = AdmissionService._serialize(row)
        out["workflow_instance_id"] = row.workflow_instance_id
        out["checklist_instance_ids"] = row.checklist_instance_ids
        out["remarks"] = row.remarks
        out["allergies"] = row.allergies
        out["chronic_conditions"] = row.chronic_conditions
        out["medication"] = row.medication
        out["address"] = row.address
        out["city"] = row.city
        out["guardian_occupation"] = row.guardian_occupation
        out["previous_board"] = row.previous_board
        out["previous_year"] = row.previous_year
        out["source"] = row.source
        out["campaign"] = row.campaign
        out["counsellor"] = row.counsellor
        out["enquiry_fee"] = row.enquiry_fee
        out["fee_selected_at"] = row.fee_selected_at.isoformat() if row.fee_selected_at else None
        out["approved_by"] = row.approved_by
        out["approved_at"] = row.approved_at.isoformat() if row.approved_at else None
        out["blood_group"] = row.blood_group
        out["pincode"] = row.pincode
        out["state_name"] = row.state_name
        out["photo_url"] = row.photo_url
        out["medical_notes"] = row.medical_notes

        # Additional info (E4) â€” 1:1 extension
        addl = (
            await session.execute(
                scope_select(select(StudentAdditionalInfo), StudentAdditionalInfo).where(StudentAdditionalInfo.admission_id == admission_id)
            )
        ).scalar_one_or_none()
        if addl is not None:
            out["additional_info"] = {
                "id": addl.id,
                "nationality": addl.nationality,
                "mother_tongue": addl.mother_tongue,
                "religion": addl.religion,
                "caste_category": addl.caste_category,
                "caste": addl.caste,
                "aadhaar_card_no": mask_pan(addl.aadhaar_card_no),
                "pan_ration_card_no": mask_pan(addl.pan_ration_card_no),
                "father_aadhaar_no": mask_pan(addl.father_aadhaar_no),
                "mother_aadhaar_no": mask_pan(addl.mother_aadhaar_no),
                "mother_bank_acc_no": mask_pan(addl.mother_bank_acc_no),
                "bank_name": addl.bank_name,
                "apaar_id": addl.apaar_id,
                "ifsc_code": mask_pan(addl.ifsc_code),
                "bank_branch": addl.bank_branch,
                "primary_admn_no": addl.primary_admn_no,
                "previous_school_class": addl.previous_school_class,
                "place_of_birth": addl.place_of_birth,
                "district": addl.district,
                "taluka": addl.taluka,
                "country": addl.country,
                "house": addl.house,
                "second_language": addl.second_language,
                "third_language": addl.third_language,
                "identification_mark_1": addl.identification_mark_1,
                "identification_mark_2": addl.identification_mark_2,
                "child_id": addl.child_id,
                "pen_no": addl.pen_no,
                "ncc_no": addl.ncc_no,
            }
        else:
            out["additional_info"] = None


        guardians = (
            await session.execute(
                scope_select(select(StudentGuardian), StudentGuardian).where(
                    StudentGuardian.admission_id == admission_id,
                    StudentGuardian.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        out["guardians"] = [
            {
                "id": g.id,
                "relation": g.relation,
                "name": g.name,
                "occupation": g.occupation,
                "qualification": g.qualification,
                "annual_income": float(g.annual_income) if g.annual_income is not None else None,
                "mobile_phone": g.mobile_phone,
                "land_phone": g.land_phone,
                "email": g.email,
                "pancard_no": mask_pan(g.pancard_no),
                "is_primary": g.is_primary,
            }
            for g in guardians
        ]

        addresses = (
            await session.execute(
                scope_select(select(StudentAddress), StudentAddress).where(
                    StudentAddress.admission_id == admission_id,
                    StudentAddress.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        out["addresses"] = [
            {
                "id": a.id,
                "kind": a.kind,
                "house_no": a.house_no,
                "street": a.street,
                "city": a.city,
                "state_name": a.state_name,
                "country": a.country,
                "pincode": a.pincode,
            }
            for a in addresses
        ]

        contacts = (
            await session.execute(
                scope_select(select(AdmissionContact), AdmissionContact).where(AdmissionContact.admission_id == admission_id)
            )
        ).scalars().all()
        out["contacts"] = [
            {"id": c.id, "kind": c.kind, "name": c.name, "phone": c.phone, "email": c.email}
            for c in contacts
        ]

        siblings = (
            await session.execute(
                scope_select(select(StudentSibling), StudentSibling).where(
                    StudentSibling.admission_id == admission_id,
                    StudentSibling.deleted_at.is_(None),
                ).order_by(StudentSibling.created_at.asc())
            )
        ).scalars().all()
        out["siblings"] = [
            {
                "id": s.id,
                "name": s.name,
                "relation": s.relation,
                "course_studying": s.course_studying,
                "institution": s.institution,
            }
            for s in siblings
        ]

        notes = (
            await session.execute(
                scope_select(select(StudentNote), StudentNote).where(
                    StudentNote.admission_id == admission_id,
                    StudentNote.deleted_at.is_(None),
                ).order_by(StudentNote.created_at.asc())
            )
        ).scalars().all()
        out["notes"] = [
            {
                "id": n.id,
                "note_text": n.note_text,
                "recorded_by": n.recorded_by,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notes
        ]

        med_note = (
            await session.execute(
                scope_select(select(StudentMedicalNote), StudentMedicalNote).where(
                    StudentMedicalNote.admission_id == admission_id,
                    StudentMedicalNote.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        out["medical_note"] = {"id": med_note.id, "notes": med_note.notes} if med_note else None

        med_obs = (
            await session.execute(
                scope_select(select(StudentMedicalObservation), StudentMedicalObservation).where(
                    StudentMedicalObservation.admission_id == admission_id,
                    StudentMedicalObservation.deleted_at.is_(None),
                ).order_by(StudentMedicalObservation.created_at.asc())
            )
        ).scalars().all()
        out["medical_observations"] = [
            {
                "id": o.id,
                "observed_on": o.observed_on.isoformat() if o.observed_on else None,
                "obs_type": o.obs_type,
                "result": o.result,
            }
            for o in med_obs
        ]

        illness = (
            await session.execute(
                scope_select(select(StudentIllnessRecord), StudentIllnessRecord).where(
                    StudentIllnessRecord.admission_id == admission_id,
                    StudentIllnessRecord.deleted_at.is_(None),
                ).order_by(StudentIllnessRecord.created_at.asc())
            )
        ).scalars().all()
        out["illness_records"] = [
            {
                "id": r.id,
                "recorded_on": r.recorded_on.isoformat() if r.recorded_on else None,
                "recorded_at": r.recorded_at.strftime("%H:%M") if r.recorded_at else None,
                "reported_by": r.reported_by,
                "illness_details": r.illness_details,
                "treatment_details": r.treatment_details,
                "further_details": r.further_details,
                "attachments": r.attachments or [],
            }
            for r in illness
        ]

        office = (
            await session.execute(
                scope_select(select(StudentOfficeUse), StudentOfficeUse).where(
                    StudentOfficeUse.admission_id == admission_id,
                    StudentOfficeUse.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if office is not None:
            flags = (
                await session.execute(
                    scope_select(select(StudentOfficeFlag), StudentOfficeFlag).where(
                        StudentOfficeFlag.admission_id == admission_id,
                        StudentOfficeFlag.deleted_at.is_(None),
                    ).order_by(StudentOfficeFlag.created_at.asc())
                )
            ).scalars().all()
            out["office_use"] = {
                "id": office.id,
                "admission_status": office.admission_status,
                "hostel_allotted": office.hostel_allotted,
                "transport_allotted": office.transport_allotted,
                "bus_route": office.bus_route,
                "stage": office.stage,
                "special_care": office.special_care,
                "declaration": office.declaration,
                "special_observations": office.special_observations,
                "special_instructions": office.special_instructions,
                "fee_adjustments": office.fee_adjustments,
                "remarks": office.remarks or [],
                "flags": [
                    {
                        "id": f.id,
                        "particular": f.particular,
                        "kind": f.kind,
                        "approved": f.approved,
                        "approval_date": f.approval_date.isoformat() if f.approval_date else None,
                        "issued_date": f.issued_date.isoformat() if f.issued_date else None,
                        "collected": f.collected,
                        "collected_date": f.collected_date.isoformat() if f.collected_date else None,
                        "remarks": f.remarks,
                    }
                    for f in flags
                ],
            }
        else:
            out["office_use"] = None

        docs = (
            await session.execute(
                scope_select(select(StudentDocument), StudentDocument).where(
                    StudentDocument.admission_id == admission_id,
                    StudentDocument.deleted_at.is_(None),
                ).order_by(StudentDocument.created_at.asc())
            )
        ).scalars().all()
        from app.services.storage.r2_client import generate_presigned_url
        doc_out = []
        for d in docs:
            url = (
                await generate_presigned_url(d.attachment_key)
                if AdmissionService._valid_attachment_key(
                    d.attachment_key,
                    admission_id=admission_id,
                    institution_id=row.institution_id,
                    kind="documents",
                )
                else None
            )
            doc_out.append({
                "id": d.id,
                "received_on": d.received_on.isoformat() if d.received_on else None,
                "document_title": d.document_title,
                "doc_type": d.doc_type,
                "received_by": d.received_by,
                "doc_location": d.doc_location,
                "collected_by": d.collected_by,
                "remarks": d.remarks,
                "attachment_key": d.attachment_key,
                "attachment_name": d.attachment_name,
                "size_bytes": d.size_bytes,
                "returned_on": d.returned_on.isoformat() if d.returned_on else None,
                "returned_by": d.returned_by,
                "signature_thumb_taken": d.signature_thumb_taken,
                "attachment_url": url,
            })
        out["documents"] = doc_out

        photos = (
            await session.execute(
                scope_select(select(StudentFamilyPhoto), StudentFamilyPhoto).where(
                    StudentFamilyPhoto.admission_id == admission_id,
                    StudentFamilyPhoto.deleted_at.is_(None),
                ).order_by(StudentFamilyPhoto.created_at.desc())
            )
        ).scalars().all()
        photo_out = []
        for p in photos:
            url = (
                await generate_presigned_url(p.attachment_key)
                if AdmissionService._valid_attachment_key(
                    p.attachment_key,
                    admission_id=admission_id,
                    institution_id=row.institution_id,
                    kind="family-photos",
                )
                else None
            )
            photo_out.append({
                "id": p.id,
                "attachment_key": p.attachment_key,
                "attachment_name": p.attachment_name,
                "content_type": p.content_type,
                "size_bytes": p.size_bytes,
                "sha256": p.sha256,
                "caption": p.caption,
                "url": url,
            })
        out["family_photos"] = photo_out
        out.update(
            (await AdmissionService._progress_map(session, [row])).get(row.id, {})
        )
        # Aggregate related data into the same detail response so the edit
        # screen does not fire separate duplicate requests for subjects/fees.
        out["subjects"] = await AdmissionService.subjects_for_context(
            session,
            section_id=row.section_id,
            programme_id=row.programme_id,
        )
        out["fee_ledger"] = None
        out["fee_summary"] = None
        if row.student_id:
            from app.services.fee_service import FeeService

            try:
                ledger = await FeeService.ledger(
                    session, row.student_id, academic_year=row.academic_year
                )
                out["fee_ledger"] = ledger
                out["fee_summary"] = ledger.get("totals")
            except Exception as exc:  # fee context must not break admission detail
                logger.warning(
                    "fee ledger unavailable for admission %s: %s", admission_id, exc
                )
        return out

    @staticmethod
    async def _progress_map(
        session: AsyncSession, rows: list[Admission]
    ) -> dict[str, dict[str, Any]]:
        """Per-admission onboarding completion over ONBOARDING_TABS.

        Bulk-loads tab presence with a handful of IN queries (no N+1), and
        mirrors the checklist/subjects rules used by the detail endpoints.
        """
        if not rows:
            return {}
        from app.models.department import Course, Program

        ids = [r.id for r in rows]

        async def _present(model: Any) -> set[str]:
            got = (
                await session.execute(
                    scope_select(
                        select(model.admission_id).where(model.admission_id.in_(ids)),
                        model,
                    )
                )
            ).scalars().all()
            return set(got)

        async def _counts(model: Any) -> dict[str, int]:
            got = (
                await session.execute(
                    scope_select(
                        select(model.admission_id, func.count())
                        .where(model.admission_id.in_(ids))
                        .group_by(model.admission_id),
                        model,
                    )
                )
            ).all()
            return {aid: int(n) for aid, n in got}

        additional_ids = await _present(StudentAdditionalInfo)
        office_ids = await _present(StudentOfficeUse)
        sibling_counts = await _counts(StudentSibling)
        note_counts = await _counts(StudentNote)
        photo_counts = await _counts(StudentFamilyPhoto)
        medical_obs_ids = await _present(StudentMedicalObservation)
        medical_ill_ids = await _present(StudentIllnessRecord)

        all_docs = (
            await session.execute(
                scope_select(
                    select(StudentDocument).where(
                        StudentDocument.admission_id.in_(ids),
                        StudentDocument.deleted_at.is_(None),
                    ),
                    StudentDocument,
                )
            )
        ).scalars().all()
        docs_by_adm: dict[str, list[Any]] = {}
        for doc in all_docs:
            docs_by_adm.setdefault(doc.admission_id, []).append(doc)

        # Subjects resolve programme/section -> department -> courses
        # (same rule as GET /admissions/{id}/subjects).
        section_ids = {r.section_id for r in rows if r.section_id}
        section_prog: dict[str, str] = {}
        if section_ids:
            sec_rows = (
                await session.execute(
                    scope_select(select(Section).where(Section.id.in_(section_ids)), Section)
                )
            ).scalars().all()
            section_prog = {s.id: s.program_id for s in sec_rows if s.program_id}
        prog_ids = {r.programme_id for r in rows if r.programme_id} | set(section_prog.values())
        prog_dept: dict[str, str] = {}
        if prog_ids:
            prog_rows = (
                await session.execute(
                    scope_select(select(Program).where(Program.id.in_(prog_ids)), Program)
                )
            ).scalars().all()
            prog_dept = {p.id: p.department_id for p in prog_rows if p.department_id}
        course_depts: set[str] = set()
        if prog_dept:
            course_rows = (
                await session.execute(
                    scope_select(
                        select(Course.department_id).where(
                            Course.department_id.in_(set(prog_dept.values()))
                        ),
                        Course,
                    )
                )
            ).scalars().all()
            course_depts = set(course_rows)

        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            attest = r.onboarding_attestations or {}
            docs_for = docs_by_adm.get(r.id, [])
            documents_complete = all(
                bool(
                    (match := next((d for d in docs_for if AdmissionService._doc_matches(d, label)), None))
                    and match.verified_at
                )
                for _key, label in REQUIRED_DOCUMENTS
            )
            medical_data = bool(
                r.medical_notes or r.allergies or r.chronic_conditions or r.medication
            ) or r.id in medical_obs_ids or r.id in medical_ill_ids
            dept_id = prog_dept.get(r.programme_id or section_prog.get(r.section_id or "", ""), "")
            tabs = {
                "admission_info": True,
                "additional_info": r.id in additional_ids,
                "fee_record": bool(r.fee_structure_id),
                "medical": medical_data or "medical" in attest,
                "sibling": sibling_counts.get(r.id, 0) > 0 or "siblings" in attest,
                "office_use": r.id in office_ids,
                "documents": documents_complete,
                "family_photos": photo_counts.get(r.id, 0) > 0 or "family_photos" in attest,
                "notes": note_counts.get(r.id, 0) > 0 or "notes" in attest,
                "subjects": dept_id in course_depts,
            }
            done = sum(1 for v in tabs.values() if v)
            out[r.id] = {
                "onboarding_progress": round(100 * done / len(ONBOARDING_TABS)),
                "onboarding_tabs": tabs,
            }
        return out

    @staticmethod
    def _filter_values(raw: str | None) -> list[str]:
        """Split a comma-separated filter param into non-empty values."""
        if not raw:
            return []
        return [part.strip() for part in str(raw).split(",") if part.strip()]

    @staticmethod
    def _search_condition(search: str):
        # Search every identifying detail collected on the admission, not
        # just the student name: office staff look people up by guardian name,
        # phone, email, city and category too. Phone matching is
        # digit-normalised so "+91 98..." finds "98...".
        term = search.strip()
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        conditions = [
            Admission.student_name.ilike(like),
            Admission.first_name.ilike(like),
            Admission.middle_name.ilike(like),
            Admission.last_name.ilike(like),
            Admission.application_no.ilike(like),
            Admission.admission_no.ilike(like),
            Admission.guardian_name.ilike(like),
            Admission.guardian_email.ilike(like),
            Admission.student_mobile.ilike(like),
            Admission.student_email.ilike(like),
            Admission.city.ilike(like),
            Admission.category.ilike(like),
        ]
        digits = "".join(ch for ch in term if ch.isdigit())
        if digits:
            digit_like = f"%{digits}%"
            for column in (Admission.guardian_phone, Admission.student_mobile):
                conditions.append(
                    func.regexp_replace(
                        func.coalesce(column, ""), r"[^0-9]", "", "g"
                    ).ilike(digit_like)
                )
        return or_(*conditions)

    @staticmethod
    def _filter_conditions(
        *,
        state: str | None = None,
        campus_id: str | None = None,
        section_id: str | None = None,
        academic_year: str | None = None,
        admission_type: str | None = None,
        gender: str | None = None,
        class_level: str | None = None,
        deleted: bool = False,
        search: str | None = None,
        include_state: bool = True,
    ) -> list[Any]:
        """Every list filter as SQL conditions — shared by list, counts, facets."""
        conditions: list[Any] = [
            Admission.deleted_at.is_not(None) if deleted else Admission.deleted_at.is_(None)
        ]
        if include_state:
            states = AdmissionService._filter_values(state)
            if states:
                conditions.append(Admission.state.in_(states))
        if campus_id:
            conditions.append(Admission.campus_id == campus_id)
        for column, raw in (
            (Admission.section_id, section_id),
            (Admission.academic_year, academic_year),
            (Admission.admission_type, admission_type),
            (Admission.class_level, class_level),
        ):
            values = AdmissionService._filter_values(raw)
            if values:
                conditions.append(column.in_(values))
        genders = AdmissionService._filter_values(gender)
        if genders:
            conditions.append(
                func.lower(Admission.gender).in_([value.lower() for value in genders])
            )
        if search and search.strip():
            conditions.append(AdmissionService._search_condition(search))
        return conditions

    @staticmethod
    def _order_by(sort: str | None):
        key = (sort or "newest").strip().lower()
        ordering = {
            "newest": (Admission.created_at.desc(), Admission.id.desc()),
            "oldest": (Admission.created_at.asc(), Admission.id.asc()),
            "name_asc": (func.lower(Admission.student_name).asc(), Admission.id.asc()),
            "name_desc": (func.lower(Admission.student_name).desc(), Admission.id.desc()),
            "admission_no": (Admission.admission_no.asc().nulls_last(), Admission.id.asc()),
            "academic_year": (
                Admission.academic_year.desc().nulls_last(),
                Admission.created_at.desc(),
                Admission.id.desc(),
            ),
        }
        return ordering.get(key, ordering["newest"])

    @staticmethod
    async def list_admissions(
        session: AsyncSession,
        *,
        state: str | None = None,
        campus_id: str | None = None,
        section_id: str | None = None,
        academic_year: str | None = None,
        admission_type: str | None = None,
        gender: str | None = None,
        class_level: str | None = None,
        deleted: bool = False,
        search: str | None = None,
        sort: str = "newest",
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        conditions = AdmissionService._filter_conditions(
            state=state,
            campus_id=campus_id,
            section_id=section_id,
            academic_year=academic_year,
            admission_type=admission_type,
            gender=gender,
            class_level=class_level,
            deleted=deleted,
            search=search,
        )
        count_stmt = scope_select(
            select(func.count()).select_from(Admission).where(*conditions), Admission
        )
        total = int((await session.execute(count_stmt)).scalar() or 0)

        stmt = (
            scope_select(select(Admission).where(*conditions), Admission)
            .order_by(*AdmissionService._order_by(sort))
            .limit(limit)
            .offset(offset)
        )
        rows = (await session.execute(stmt)).scalars().all()
        progress = await AdmissionService._progress_map(session, rows)
        items = []
        for r in rows:
            item = AdmissionService._serialize(r)
            item.update(progress.get(r.id, {}))
            items.append(item)
        return items, total

    @staticmethod
    async def admission_state_counts(
        session: AsyncSession,
        *,
        campus_id: str | None = None,
        section_id: str | None = None,
        academic_year: str | None = None,
        admission_type: str | None = None,
        gender: str | None = None,
        class_level: str | None = None,
        deleted: bool = False,
        search: str | None = None,
    ) -> dict[str, int]:
        """Per-state counts under the active filters (state filter excluded)."""
        conditions = AdmissionService._filter_conditions(
            campus_id=campus_id,
            section_id=section_id,
            academic_year=academic_year,
            admission_type=admission_type,
            gender=gender,
            class_level=class_level,
            deleted=deleted,
            search=search,
            include_state=False,
        )
        stmt = (
            scope_select(
                select(Admission.state, func.count())
                .select_from(Admission)
                .where(*conditions),
                Admission,
            )
            .group_by(Admission.state)
        )
        rows = (await session.execute(stmt)).all()
        return {str(state or ""): int(count) for state, count in rows}

    @staticmethod
    async def admission_filter_options(session: AsyncSession) -> dict[str, Any]:
        """Distinct filter values under the current campus scope (indexed paths)."""
        base = [Admission.deleted_at.is_(None)]

        year_rows = (
            await session.execute(
                scope_select(
                    select(Admission.academic_year)
                    .where(*base, Admission.academic_year.is_not(None))
                    .distinct(),
                    Admission,
                )
            )
        ).scalars().all()
        academic_years = {str(y) for y in year_rows}
        try:
            term_years = (
                await session.execute(
                    scope_select(select(AcademicTerm.academic_year), AcademicTerm)
                )
            ).scalars().all()
            academic_years |= {str(y) for y in term_years if y}
        except Exception:
            pass

        configured_types: list[str] = []
        try:
            raw_types = await get_setting("admission_types", session=session)
            if isinstance(raw_types, (list, tuple)):
                configured_types = [str(v) for v in raw_types if str(v).strip()]
        except Exception:
            configured_types = []
        type_rows = (
            await session.execute(
                scope_select(
                    select(Admission.admission_type)
                    .where(*base, Admission.admission_type.is_not(None))
                    .distinct(),
                    Admission,
                )
            )
        ).scalars().all()
        admission_types = list(
            dict.fromkeys([*configured_types, *sorted(str(t) for t in type_rows if t)])
        )

        gender_rows = (
            await session.execute(
                scope_select(
                    select(Admission.gender)
                    .where(*base, Admission.gender.is_not(None))
                    .distinct(),
                    Admission,
                )
            )
        ).scalars().all()
        canonical = {"male": "Male", "female": "Female", "other": "Other"}
        seen_genders: list[str] = ["Male", "Female", "Other"]
        extras: set[str] = set()
        for raw in gender_rows:
            key = str(raw).strip().lower()
            if not key:
                continue
            label = canonical.get(key)
            if label is None:
                extras.add(str(raw).strip().title())
        genders = [*seen_genders, *sorted(extras)]

        class_rows = (
            await session.execute(
                scope_select(
                    select(Admission.class_level)
                    .where(*base, Admission.class_level.is_not(None))
                    .distinct(),
                    Admission,
                )
            )
        ).scalars().all()
        class_levels = sorted({str(c) for c in class_rows if c})

        section_rows = (
            await session.execute(
                scope_select(
                    select(Section.id, Section.name, Section.class_level)
                    .join(Admission, Admission.section_id == Section.id)
                    .where(*base, Section.deleted_at.is_(None))
                    .distinct(),
                    Section,
                )
            )
        ).all()
        sections = sorted(
            (
                {"id": row[0], "name": row[1], "class_level": row[2]}
                for row in section_rows
            ),
            key=lambda s: (str(s["name"] or "")),
        )

        return {
            "academic_years": sorted(academic_years, reverse=True),
            "admission_types": admission_types,
            "genders": genders,
            "class_levels": class_levels,
            "sections": sections,
        }

    # ------------------------------------------------------------------
    # flow
    # ------------------------------------------------------------------
    @staticmethod
    async def act(
        admission_id: str,
        action: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        comment: str | None = None,
        fee_structure_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move an admission along its workflow.

        ``agree_fee`` additionally records the agreed fee structure, because
        the fee module is not built yet and the agreement must not be lost.
        """
        if session is not None:
            return await AdmissionService._act_in(
                session,
                admission_id=admission_id,
                action=action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
                fee_structure_id=fee_structure_id,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await AdmissionService._act_in(
                own,
                admission_id=admission_id,
                action=action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
                fee_structure_id=fee_structure_id,
            )
            await own.commit()
            return result

    @staticmethod
    async def _act_in(
        session: AsyncSession,
        *,
        admission_id: str,
        action: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        comment: str | None,
        fee_structure_id: str | None,
    ) -> dict[str, Any]:
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        AdmissionService._assert_not_deleted(admission)
        if not admission.workflow_instance_id:
            raise AdmissionStateError("Admission has no workflow instance")

        if action == "agree_fee" and not fee_structure_id:
            raise AdmissionError("agree_fee requires fee_structure_id")

        if action == "approve":
            # Enforcement: mandatory documents must be present AND verified
            # before approval. Checked before the workflow transition so a
            # refusal never leaves a half-moved workflow behind.
            checklist = await AdmissionService.checklist(session, admission.id)
            if not checklist["complete"]:
                missing = [r["label"] for r in checklist["required"] if not r["verified"]]
                raise AdmissionStateError(
                    "Mandatory documents incomplete or unverified: " + ", ".join(missing)
                )
            # Guardian-phone OTP gate (per-institution setting): approval is
            # refused server-side until the stored guardian phone is verified.
            try:
                await GuardianOtpService.assert_guardian_verified_for_approval(
                    session, admission
                )
            except GuardianOtpRequiredError as exc:
                raise AdmissionStateError(str(exc)) from exc

        result = await WorkflowEngine.act(
            instance_id=admission.workflow_instance_id,
            action=action,
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            comment=comment,
            fee_structure_id=fee_structure_id,
            session=session,
        )

        # Keep the mirror in step with the workflow - the workflow is truth.
        admission.state = result["state"]
        if action == "agree_fee":
            admission.fee_structure_id = fee_structure_id
            admission.fee_selected_at = utc_now()
        if action == "approve":
            admission.approved_by = actor_id
            admission.approved_at = utc_now()
        await session.flush()

        out = AdmissionService._serialize(admission)
        out["action"] = action
        out["state"] = result["state"]
        if action in ("submit", "agree_fee", "approve", "reject"):
            out["guardian_notification"] = await AdmissionService._notify_guardian(
                session, admission, action, comment=comment,
            )
        if action == "approve":
            # Best-effort WhatsApp welcome to the verified guardian phone.
            # A gateway failure is reported in the result, never rolled back.
            out["guardian_welcome_whatsapp_sent"] = (
                await GuardianOtpService.send_admission_welcome(session, admission)
            )
        return out

    # ------------------------------------------------------------------
    # delete (admin tombstone) + onboarding attestations
    # ------------------------------------------------------------------
    @staticmethod
    async def delete_admission(
        admission_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Soft-delete an admission permanently (display-only afterwards).

        Enrolled students can never be deleted — they exit through the
        withdrawal flow, because fees/attendance/exams already hang off
        the student record. Cancelled admissions can be resumed instead;
        deletion is the terminal, irreversible path.
        """
        if session is not None:
            return await AdmissionService._delete_in(session, admission_id, actor_id=actor_id)
        factory = get_session_factory()
        async with factory() as own:
            result = await AdmissionService._delete_in(own, admission_id, actor_id=actor_id)
            await own.commit()
            return result

    @staticmethod
    async def _delete_in(
        session: AsyncSession, admission_id: str, *, actor_id: str | None
    ) -> dict[str, Any]:
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        if admission.deleted_at is not None:
            raise AdmissionStateError("Admission is already deleted")
        if admission.state == "student" or admission.student_id:
            raise AdmissionStateError(
                "Enrolled student admissions cannot be deleted; use the withdrawal flow"
            )
        admission.deleted_at = utc_now()
        await session.flush()
        logger.info(
            "admission deleted (tombstone): %s (%s) by %s",
            admission.application_no, admission.id, actor_id,
        )
        return AdmissionService._serialize(admission)

    @staticmethod
    async def attest(
        session: AsyncSession,
        admission_id: str,
        tab: str,
        *,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Stamp a tab as attested-none (truthfully empty) for progress."""
        if tab not in ATTESTABLE_TABS:
            raise AdmissionError(
                f"Tab {tab!r} cannot be attested; attestable tabs: {sorted(ATTESTABLE_TABS)}"
            )
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        AdmissionService._assert_not_deleted(admission)
        attestations = dict(admission.onboarding_attestations or {})
        attestations[tab] = {"by": actor_id, "at": utc_now().isoformat()}
        admission.onboarding_attestations = attestations
        await session.flush()
        progress = (
            await AdmissionService._progress_map(session, [admission])
        ).get(admission.id, {})
        return {"admission_id": admission.id, "tab": tab, "attestations": attestations, **progress}

    # ------------------------------------------------------------------
    # document checklist, merit/seats, guardian notification, printing
    # ------------------------------------------------------------------
    @staticmethod
    def _doc_matches(doc: Any, label: str) -> bool:
        wanted = " ".join(label.lower().split())
        for value in (getattr(doc, "doc_type", None), getattr(doc, "document_title", None)):
            if value and " ".join(str(value).lower().split()) == wanted:
                return True
        return False

    @staticmethod
    async def checklist(session: AsyncSession, admission_id: str) -> dict[str, Any]:
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        docs = (await session.execute(scope_select(
            select(StudentDocument).where(
                StudentDocument.admission_id == admission_id,
                StudentDocument.deleted_at.is_(None),
            ),
            StudentDocument,
        ))).scalars().all()
        required = []
        for key, label in REQUIRED_DOCUMENTS:
            match = next((d for d in docs if AdmissionService._doc_matches(d, label)), None)
            required.append({
                "key": key,
                "label": label,
                "present": match is not None,
                "verified": bool(match and match.verified_at),
                "document_id": match.id if match else None,
                "verified_by": match.verified_by if match else None,
            })
        return {
            "admission_id": admission_id,
            "required": required,
            "complete": all(r["verified"] for r in required),
        }

    @staticmethod
    async def enrolment_readiness(
        session: AsyncSession, admission_id: str
    ) -> dict[str, Any]:
        """Everything that must be true before Enrol, shown as explicit checks.

        Only checks whose ``required`` flag is true block enrolment. The
        guardian OTP check follows the per-institution
        ``guardian_phone_otp_required`` setting: required when that setting
        is on (approval is gated on it too), informational when it is off.
        """
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")

        checks: list[dict[str, Any]] = []

        def add(key: str, label: str, ok: bool, detail: str, required: bool = True) -> None:
            checks.append({"key": key, "label": label, "ok": bool(ok), "detail": detail, "required": required})

        add(
            "state", "Approved",
            admission.state == "approved",
            f"Current workflow state: {admission.state}",
        )
        has_identity = bool(
            admission.student_name.strip()
            and (admission.first_name or admission.last_name)
            and admission.guardian_name
            and admission.guardian_phone
        )
        add(
            "identity", "Student and guardian identity",
            has_identity,
            "Student name, first/last name, guardian name and phone are captured"
            if has_identity else "Student or guardian identity is incomplete",
        )
        otp_required = await guardian_phone_otp_required(session)
        add(
            "phone_verified",
            "Guardian phone verified" if otp_required else "Guardian phone verified (optional)",
            admission.guardian_phone_verified_at is not None,
            "WhatsApp OTP verified" if admission.guardian_phone_verified_at
            else (
                "Not verified — WhatsApp OTP verification is required before approval"
                if otp_required
                else "Not verified — optional unless your institution requires it"
            ),
            required=otp_required,
        )

        checklist = await AdmissionService.checklist(session, admission_id)
        missing_docs = [r["label"] for r in checklist["required"] if not r["verified"]]
        add(
            "documents", "Mandatory documents verified",
            checklist["complete"],
            "All five documents verified" if checklist["complete"]
            else "Missing or unverified: " + ", ".join(missing_docs),
        )
        add(
            "fee", "Fee structure agreed",
            bool(admission.fee_structure_id and admission.fee_selected_at),
            "Fee agreed and recorded" if admission.fee_structure_id and admission.fee_selected_at
            else "Agree a fee structure in the list before enrolment",
        )

        term = None
        if admission.term_id:
            term = (
                await session.execute(
                    scope_select(
                        select(AcademicTerm).where(AcademicTerm.id == admission.term_id),
                        AcademicTerm,
                    )
                )
            ).scalar_one_or_none()
        else:
            stmt = scope_select(select(AcademicTerm), AcademicTerm)
            if admission.academic_year:
                stmt = stmt.where(AcademicTerm.academic_year == admission.academic_year)
            term = (await session.execute(stmt.order_by(AcademicTerm.starts_on))).scalars().first()
        term_ok = term is not None and (
            getattr(term, "status", "active") in (None, "active")
        )
        add(
            "academic_term", "Active academic term",
            term_ok,
            f"{term.academic_year} · {term.name} ({term.status})" if term else "No configured term for this year",
        )

        seat_detail = "No section assigned — seat check not applicable"
        seat_ok = admission.section_id is None
        if admission.section_id:
            section = (
                await session.execute(
                    scope_select(
                        select(Section).where(Section.id == admission.section_id), Section
                    )
                )
            ).scalar_one_or_none()
            if section is None:
                seat_detail = "Assigned section no longer exists"
            elif section.capacity is None:
                seat_ok, seat_detail = True, f"{section.name}: unlimited capacity"
            else:
                enrolled = await session.scalar(
                    scope_select(
                        select(func.count()).select_from(Admission).where(
                            Admission.section_id == admission.section_id,
                            Admission.state == "student",
                        ),
                        Admission,
                    )
                )
                approved = await session.scalar(
                    scope_select(
                        select(func.count()).select_from(Admission).where(
                            Admission.section_id == admission.section_id,
                            Admission.state == "approved",
                            Admission.id != admission.id,
                        ),
                        Admission,
                    )
                )
                used = int(enrolled or 0) + int(approved or 0)
                seat_ok = used < int(section.capacity)
                seat_detail = f"{section.name}: {used}/{section.capacity} seats used"
        add("seat", "Seat available", seat_ok, seat_detail)

        return {
            "admission_id": admission_id,
            "state": admission.state,
            "checks": checks,
            "can_enrol": all(c["ok"] for c in checks if c["required"]),
            "blocking": [c["label"] for c in checks if c["required"] and not c["ok"]],
        }

    @staticmethod
    async def verify_document(
        session: AsyncSession, admission_id: str, document_id: str,
        *, verified: bool, actor_id: str | None,
    ) -> dict[str, Any]:
        doc = (await session.execute(scope_select(
            select(StudentDocument).where(StudentDocument.id == document_id),
            StudentDocument,
        ))).scalar_one_or_none()
        if doc is None or doc.admission_id != admission_id or doc.deleted_at is not None:
            raise AdmissionNotFoundError(f"No document {document_id!r} on this admission")
        owning = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if owning is not None:
            AdmissionService._assert_not_deleted(owning)
        if verified:
            doc.verified_at = utc_now()
            doc.verified_by = actor_id
        else:
            doc.verified_at = None
            doc.verified_by = None
        doc.updated_at = utc_now()
        await session.flush()
        return {
            "id": doc.id,
            "verified": doc.verified_at is not None,
            "verified_by": doc.verified_by,
            "verified_at": doc.verified_at.isoformat() if doc.verified_at else None,
        }

    @staticmethod
    async def seat_matrix(
        session: AsyncSession, *, academic_year: str | None = None,
    ) -> list[dict[str, Any]]:
        from app.models.department import Program

        stmt = scope_select(
            select(Section).where(Section.deleted_at.is_(None)), Section,
        )
        if academic_year:
            stmt = stmt.where(Section.academic_year == academic_year)
        sections = (await session.execute(stmt.order_by(Section.name))).scalars().all()

        # Workflow states: enrolment lands on "student" (see seed_workflows).
        counts_stmt = scope_select(
            select(Admission.section_id, Admission.state, func.count(Admission.id))
            .where(Admission.section_id.is_not(None), Admission.state.in_(["approved", "student"])),
            Admission,
        )
        if academic_year:
            counts_stmt = counts_stmt.where(Admission.academic_year == academic_year)
        counts = {
            (sid, state): int(n)
            for sid, state, n in (await session.execute(
                counts_stmt.group_by(Admission.section_id, Admission.state)
            )).all()
        }
        programme_names: dict[str, str] = {}
        programme_ids = {s.program_id for s in sections if s.program_id}
        if programme_ids:
            for pid, pname in (await session.execute(
                scope_select(
                    select(Program.id, Program.name).where(Program.id.in_(programme_ids)),
                    Program,
                )
            )).all():
                programme_names[pid] = pname

        out = []
        for sec in sections:
            enrolled = counts.get((sec.id, "student"), 0)
            approved = counts.get((sec.id, "approved"), 0)
            capacity = sec.capacity
            out.append({
                "section_id": sec.id,
                "section_name": sec.name,
                "programme_id": sec.program_id,
                "programme_name": programme_names.get(sec.program_id or ""),
                "academic_year": sec.academic_year,
                "capacity": capacity,
                "enrolled": enrolled,
                "approved": approved,
                "available": (
                    capacity - enrolled - approved if capacity is not None else None
                ),
            })
        return out

    @staticmethod
    async def merit_list(
        session: AsyncSession, *, programme_id: str | None = None,
        academic_year: str | None = None, state: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(Admission), Admission)
        if programme_id:
            stmt = stmt.where(Admission.programme_id == programme_id)
        if academic_year:
            stmt = stmt.where(Admission.academic_year == academic_year)
        if state:
            stmt = stmt.where(Admission.state == state)
        stmt = stmt.order_by(
            Admission.previous_percentage.desc().nulls_last(),
            Admission.application_no.asc(),
        ).limit(max(1, min(int(limit or 100), 500)))
        rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "rank": i + 1,
                "admission_id": r.id,
                "application_no": r.application_no,
                "student_name": r.student_name,
                "previous_percentage": r.previous_percentage,
                "previous_school": r.previous_school,
                "programme_id": r.programme_id,
                "section_id": r.section_id,
                "state": r.state,
                "academic_year": r.academic_year,
            }
            for i, r in enumerate(rows)
        ]

    @staticmethod
    async def _notify_guardian(
        session: AsyncSession, admission: Admission, action: str,
        *, comment: str | None = None,
    ) -> dict[str, Any]:
        """Record an in-app decision notification for the guardian account.

        Best-effort by design: a notification failure must never fail the
        admission action itself. Guardians without a linked user account
        (matched by email) get no stored notification — the response says
        so honestly instead of pretending an SMS/email was sent.
        """
        result: dict[str, Any] = {"recorded": False, "channel": None}
        try:
            from uuid import uuid4

            from app.models.notification import StoredNotification

            email = admission.guardian_email
            if not email:
                guardian = (await session.execute(
                    select(StudentGuardian)
                    .where(StudentGuardian.admission_id == admission.id)
                    .order_by(StudentGuardian.is_primary.desc())
                    .limit(1)
                )).scalar_one_or_none()
                email = getattr(guardian, "email", None) if guardian else None
            if not email:
                return result
            user = (await session.execute(
                scope_select(
                    select(User).where(User.email == email, User.is_active.is_(True)),
                    User,
                )
            )).scalars().first()
            if user is None:
                return result

            titles = {
                "submit": "Application received",
                "agree_fee": "Fee structure agreed",
                "approve": "Admission approved",
                "reject": "Admission update",
                "enrol": "Student enrolled",
            }
            title = titles.get(action, "Admission update")
            body = (
                f"Application {admission.application_no} for {admission.student_name}: "
                f"{action}." + (f" {comment}" if comment else "")
            )
            now = utc_now()
            session.add(StoredNotification(
                id=str(uuid4()),
                institution_id=admission.institution_id,
                user_id=user.id,
                type="admission_decision",
                notification_type="admission_decision",
                title=title,
                body=body,
                data={
                    "admission_id": admission.id,
                    "application_no": admission.application_no,
                    "action": action,
                },
                event_id=str(uuid4()),
                created_at=now,
            ))
            await session.flush()
            result = {"recorded": True, "channel": "in_app", "user_id": user.id}
            try:
                from app.services.system.websocket_manager import manager

                await manager.broadcast_to_user(user.id, {
                    "type": "notification",
                    "event": "notification",
                    "title": title,
                    "body": body,
                    "data": {"admission_id": admission.id, "action": action},
                })
            except Exception:
                pass
        except Exception:
            logger.warning("guardian notification failed for admission %s", admission.id, exc_info=True)
        return result

    @staticmethod
    async def print_html(session: AsyncSession, admission_id: str) -> str:
        import html as _html

        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        from app.models.institution import Institution

        inst = await session.get(Institution, admission.institution_id or "")
        inst_name = inst.name if inst else (admission.institution_id or "Institution")

        def row(label: str, value: Any) -> str:
            text = "" if value is None else str(value)
            return f"<tr><th>{_html.escape(label)}</th><td>{_html.escape(text)}</td></tr>"

        rows = "".join([
            row("Application No", admission.application_no),
            row("Admission No", admission.admission_no),
            row("Status", admission.state),
            row("Student Name", admission.student_name),
            row("Date of Birth", admission.dob),
            row("Gender", admission.gender),
            row("Blood Group", admission.blood_group),
            row("Address", admission.address),
            row("City / State / PIN", f"{admission.city or ''} {admission.state_name or ''} {admission.pincode or ''}".strip()),
            row("Guardian", f"{admission.guardian_name or ''} ({admission.guardian_relation or ''})"),
            row("Guardian Phone", admission.guardian_phone),
            row("Guardian Email", admission.guardian_email),
            row("Previous School", admission.previous_school),
            row("Previous Class / Board", f"{admission.previous_class or ''} / {admission.previous_board or ''}"),
            row("Previous Percentage", admission.previous_percentage),
            row("Programme / Section", f"{admission.programme_id or ''} / {admission.section_id or ''}"),
            row("Academic Year", admission.academic_year),
            row("Roll Number", admission.roll_number),
            row("Fee Structure", admission.fee_structure_id),
            row("Source", admission.source),
            row("Applied On", admission.created_at.date() if admission.created_at else ""),
        ])
        return (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>Admission { _html.escape(admission.application_no) }</title>"
            "<style>body{font-family:Arial,sans-serif;padding:32px;color:#111}h1{font-size:20px}"
            "table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:6px 10px;text-align:left}"
            "th{width:220px;background:#f3f4f6}</style></head><body>"
            f"<h1>{_html.escape(inst_name)} — Admission Form</h1>"
            f"<p>Application No: {_html.escape(admission.application_no)}</p>"
            f"<table>{rows}</table>"
            "<p style='margin-top:24px;color:#555'>Generated from IntelliAttend admissions. "
            "Verify details against the original documents before filing.</p>"
            "</body></html>"
        )

    # ------------------------------------------------------------------
    # Stage 3 - enrolment
    # ------------------------------------------------------------------
    @staticmethod
    async def commit_admission(
        data: dict[str, Any],
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Unified intake: create the admission AND the student in one transaction.

        Pending guardian/parent details are collected later through the secure
        parent onboarding link, so document verification and guardian OTP do not
        block the initial student record. The workflow ``commit`` transition
        (draft -> student, capability admission:enrol) is the single authority
        for this shortcut.
        """
        if session is not None:
            return await AdmissionService._commit_in(
                session, data, actor_id=actor_id, actor_capabilities=actor_capabilities
            )
        factory = get_session_factory()
        async with factory() as own:
            result = await AdmissionService._commit_in(
                own, data, actor_id=actor_id, actor_capabilities=actor_capabilities
            )
            await own.commit()
            return result

    @staticmethod
    async def _commit_in(
        session: AsyncSession,
        data: dict[str, Any],
        *,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
    ) -> dict[str, Any]:
        commit_started = _time.perf_counter()
        created = await AdmissionService._create_enquiry_in(
            session, data, created_by=actor_id
        )
        _log_phase("commit_enquiry", commit_started, created.get("id"))
        transition = await WorkflowEngine.act(
            instance_id=created["workflow_instance_id"],
            action="commit",
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            session=session,
        )
        result = await AdmissionService._enrol_in(
            session,
            admission_id=created["id"],
            roll_number=str(data.get("roll_number") or ""),
            academic_year=str(data.get("academic_year") or ""),
            semester=str(data.get("semester") or "1"),
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            admission_no=data.get("admission_no"),
            commit_transition=transition,
        )
        _log_phase("commit", commit_started, created.get("id"))
        return result

    @staticmethod
    async def enrol(
        admission_id: str,
        *,
        roll_number: str,
        academic_year: str,
        semester: str = "1",
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Turn an approved admission into a student.

        Allocates the admission number, creates the user and the student
        profile, and publishes ``admission.committed``. The subscribers do
        the rest (fee template, checklists, notifications) so this function
        has one job.
        """
        if session is not None:
            return await AdmissionService._enrol_in(
                session,
                admission_id=admission_id,
                roll_number=roll_number,
                academic_year=academic_year,
                semester=semester,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
            )

        factory = get_session_factory()
        async with factory() as own:
            result = await AdmissionService._enrol_in(
                own,
                admission_id=admission_id,
                roll_number=roll_number,
                academic_year=academic_year,
                semester=semester,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
            )
            await own.commit()
            return result

    @staticmethod
    @staticmethod
    async def _validate_enrolment_placement(
        session: AsyncSession, admission: Admission
    ) -> str | None:
        """STUDENT-002/003: batch, section and programme must agree.

        Returns the department derived from the programme so enrolment never
        hardcodes ``department_id=None``. Refuses an ECE batch being enrolled
        into an AIML programme, or a section that belongs to another programme.
        """
        from app.core.validation import email_format
        from app.models.admission_batch import AdmissionBatch
        from app.models.department import Program

        programme_id = admission.programme_id
        if admission.batch_id:
            batch = guard_fetch_or_none(
                await session.get(AdmissionBatch, admission.batch_id)
            )
            if batch is None:
                raise AdmissionError("BATCH_NOT_FOUND")
            if programme_id and batch.program_id and batch.program_id != programme_id:
                raise AdmissionError("BATCH_PROGRAMME_MISMATCH")

        if admission.section_id:
            section = guard_fetch_or_none(
                await session.get(Section, admission.section_id)
            )
            if section is None:
                raise AdmissionError("SECTION_NOT_FOUND")
            if programme_id and section.program_id and section.program_id != programme_id:
                raise AdmissionError("SECTION_PROGRAMME_MISMATCH")
            if not programme_id and section.program_id:
                admission.programme_id = section.program_id
                programme_id = section.program_id

        department_id = None
        if programme_id:
            program = guard_fetch_or_none(await session.get(Program, programme_id))
            department_id = program.department_id if program else None

        if admission.guardian_email:
            try:
                email_format(admission.guardian_email)
            except ValueError as exc:
                raise AdmissionError("INVALID_GUARDIAN_EMAIL") from exc
        return department_id

    @staticmethod
    def resolve_enrolment_roll(roll_number: str | None, admission_no: str | None) -> str:
        """Blank roll numbers fall back to the unique admission number (F1)."""
        return (roll_number or "").strip().upper() or (admission_no or "")

    async def _enrol_in(
        session: AsyncSession,
        *,
        admission_id: str,
        roll_number: str,
        academic_year: str,
        semester: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        admission_no: str | None = None,
        commit_transition: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        enrol_started = _time.perf_counter()
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        if commit_transition is None and admission.state != "approved":
            raise AdmissionStateError(
                f"Only an approved admission can be enrolled (state={admission.state!r})"
            )
        # STUDENT-002/003: validate cross-entity placement BEFORE any side
        # effect (user, profile, numbering, workflow publication).
        department_id = await AdmissionService._validate_enrolment_placement(
            session, admission
        )
        # The workflow is the authority. Check the transition and capability
        # BEFORE any user/profile/enrolment side effect so a denial cannot
        # leave a half-enrolled student behind.
        if commit_transition is not None:
            transition = commit_transition
        else:
            transition = await WorkflowEngine.act(
                instance_id=admission.workflow_instance_id,
                action="enrol",
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                session=session,
                allow_admission_enrol=True,
            )
        # B2/A5: the year is not caller-controlled truth. It must be a real
        # academic term belonging to this institution.
        from app.core.academic import AcademicYearError, validate_academic_year

        tenant_id = getattr(admission, "institution_id", None)
        if not tenant_id:
            raise AdmissionError("Admission has no institution")
        try:
            academic_year = await validate_academic_year(session, tenant_id, academic_year)
        except AcademicYearError as exc:
            raise AdmissionError(str(exc)) from exc
        # A configured year is not enough: new enrolments require an ACTIVE term.
        # `closing`/`archived` terms remain readable for historical records and
        # fee settlement, but cannot admit new students.
        from app.models.academic_term import AcademicTerm

        active_term = await session.scalar(
            select(AcademicTerm.id).where(
                AcademicTerm.institution_id == tenant_id,
                AcademicTerm.academic_year == academic_year,
                AcademicTerm.status == "active",
            )
        )
        if active_term is None:
            raise AdmissionError(f"Academic year {academic_year!r} is not active for admissions")
        if admission.student_id:
            raise AdmissionStateError("Admission is already enrolled")

        ctx = get_tenant_context()
        # The tenant comes from the admission row, never from ambient context
        # guessing. Both must agree when a context exists.
        if ctx and ctx.tenant_id and ctx.tenant_id != admission.institution_id:
            raise AdmissionError("Admission belongs to a different institution")
        tenant_id = admission.institution_id or (ctx.tenant_id if ctx else None)
        if not tenant_id:
            raise AdmissionError("Admission has no institution")

        scope = await AdmissionService._series_scope(session, admission.campus_id)
        fiscal = await AdmissionService._fiscal_key(session)
        prefix = str(
            await get_setting("admission_number_prefix", session=session) or "ADM"
        )
        if admission_no and admission_no.strip():
            cleaned = admission_no.strip().upper()
            if not re.fullmatch(r"[A-Z0-9][A-Z0-9\-/]{0,39}", cleaned):
                raise AdmissionError("Admission number must be 1-40 letters, digits, '-' or '/'")
            clash = await session.scalar(
                scope_select(
                    select(Admission.id).where(Admission.admission_no == cleaned),
                    Admission,
                )
            )
            if clash is not None:
                raise AdmissionError(f"Admission number {cleaned!r} is already in use")
            admission_no = cleaned
            roll = AdmissionService.resolve_enrolment_roll(roll_number, cleaned)
        else:
            admission_no = await AdmissionService._allocate_admission_no(
                session, scope=scope, fiscal_key=fiscal, prefix=prefix
            )
            # F1: roll_number is NOT NULL and unique per tenant. When the clerk
            # leaves it blank, fall back to the freshly allocated unique
            # admission_no instead of storing "" (which collides on student #2).
            roll = AdmissionService.resolve_enrolment_roll(roll_number, admission_no)

        # The student account is derived from the tenant, never from a
        # hard-coded domain. Two schools can both have a "26-001".
        user_id, email_domain = await student_identity(
            session, roll, institution_id=tenant_id
        )
        existing = guard_fetch_or_none(await session.get(User, user_id))
        if existing is not None:
            raise AdmissionError(f"A student already exists for roll number {roll!r}")

        user = User(
            id=user_id,
            email=admission.guardian_email or user_id,
            role="student",
            name=admission.student_name,
            phone=admission.guardian_phone,
            auth_status="pending",
            first_login_completed=False,
            is_active=True,
        )
        stamp_instance(user)
        session.add(user)

        from app.models.student_profile import StudentProfile

        profile = StudentProfile(
            user_id=user_id,
            roll_number=roll,
            section_id=admission.section_id,
            # The class level is the institution's own label, carried from the
            # application (or the section) — never inferred from batch year.
            class_level=admission.class_level,
            department_id=department_id,
            program_id=admission.programme_id,
            year=1,  # legacy numeric year; class_level is authoritative for display
            enrollment_year=admission.batch_year,
            dob=admission.dob,
            gender=admission.gender,
            father_name=admission.guardian_name,
            father_phone=admission.guardian_phone,
            permanent_address=admission.address,
            admission_type=admission.admission_type,
            entrance_rank=None,
            ssc_school=admission.previous_school,
            ssc_score=admission.previous_percentage,
            ssc_passout_year=admission.previous_year,
        )
        stamp_instance(profile)
        session.add(profile)

        admission.admission_no = admission_no
        admission.roll_number = roll
        admission.student_id = user_id
        admission.enrolled_at = utc_now()

        # Phase 5: the roll series only proposes a number — the person at the
        # enrol dialog confirmed `roll`. Advance it by one so the next
        # proposal moves on. Advisory: a numbering failure never leaves a
        # half-enrolled student (the service logs and returns cleanly).
        from app.services.roll_number_service import consume as _consume_roll

        await _consume_roll(session, admission.section_id)

        # Mirror the authoritative workflow state.
        admission.state = transition["state"]

        # Seat the student when a section is known.
        if admission.section_id:
            from app.models.department import Section
            from app.models.enrollment import Enrollment

            # B3: a section belongs to one academic year. Never enrol a Year 1
            # student into a Year 2 section because an id was passed by hand.
            section = guard_fetch_or_none(await session.get(Section, admission.section_id))
            if section is None or section.institution_id != tenant_id:
                raise AdmissionError("The selected section does not belong to this institution")
            if section.academic_year != academic_year:
                raise AdmissionError(
                    f"Section {section.id!r} belongs to {section.academic_year}, "
                    f"not {academic_year}"
                )
            if section.capacity is not None:
                # Exclude self: the workflow mirror above already flipped
                # this admission to "student" inside the same transaction.
                enrolled_count = await session.scalar(scope_select(
                    select(func.count(Admission.id)).where(
                        Admission.section_id == section.id,
                        Admission.state == "student",
                        Admission.id != admission.id,
                    ),
                    Admission,
                ))
                if (enrolled_count or 0) >= section.capacity:
                    raise AdmissionStateError(
                        f"Section {section.id!r} is full (capacity {section.capacity})"
                    )

            enrollment = Enrollment(
                student_id=user_id,
                section_id=admission.section_id,
                academic_year=academic_year,
                semester=semester,
                status="active",
            )
            stamp_instance(enrollment)
            session.add(enrollment)

        await session.flush()
        _log_phase("enrol", enrol_started, admission.id)

        # One event, many subscribers. Inline delivery keeps the fee agreement
        # and onboarding checklist immediate; a failing subscriber does not
        # roll back the enrolment and is retried by OutboxDispatcher.
        outbox_started = _time.perf_counter()
        await Outbox.publish_and_dispatch(
            session,
            event_type="admission.committed",
            aggregate_type="admission",
            aggregate_id=admission.id,
            payload={
                "admission_id": admission.id,
                "admission_no": admission_no,
                "application_no": admission.application_no,
                "student_id": user_id,
                "student_name": admission.student_name,
                "roll_number": roll,
                "section_id": admission.section_id,
                "class_level": admission.class_level,
                "programme_id": admission.programme_id,
                "campus_id": admission.campus_id,
                "fee_structure_id": admission.fee_structure_id,
                "institution_id": admission.institution_id,
                "guardian_phone": admission.guardian_phone,
                "guardian_email": admission.guardian_email,
            },
            dedupe_key=f"admission.committed:{admission.id}",
        )
        _log_phase("outbox", outbox_started, admission.id)

        logger.info(
            "admission enrolled: %s -> student %s (%s)",
            admission_no,
            user_id,
            admission.id,
        )
        out = AdmissionService._serialize(admission)
        out["student_id"] = user_id
        out["admission_no"] = admission_no
        out["guardian_notification"] = await AdmissionService._notify_guardian(
            session, admission, "enrol",
        )
        # Best-effort: send secure guardian onboarding link (parent completes remaining details).
        # Bounded so an unreachable WhatsApp gateway can never stall enrolment.
        import asyncio

        onboarding_started = _time.perf_counter()
        try:
            from app.services.admission_onboarding import send_onboarding_link
            out["guardian_onboarding_link"] = await asyncio.wait_for(
                send_onboarding_link(session, admission_id=admission.id, actor_id=actor_id),
                timeout=3,
            )
        except TimeoutError:
            logger.warning("admission onboarding link timed out for %s", admission.id)
            out["guardian_onboarding_link"] = {"sent": False, "error": "timeout"}
        except Exception as exc:  # noqa: BLE001 - must never fail enrolment
            logger.warning("admission onboarding link send failed for %s: %s", admission.id, exc)
            out["guardian_onboarding_link"] = {"sent": False, "error": str(exc)[:200]}
        _log_phase("onboarding_link", onboarding_started, admission.id)
        return out

    @staticmethod
    async def _sync_guardians(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:

        if payload is None:
            return
        # soft-delete existing, then re-insert (idempotent re-sync)
        existing = (
            await session.execute(
                scope_select(select(StudentGuardian), StudentGuardian).where(
                    StudentGuardian.admission_id == admission_id,
                    StudentGuardian.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for row in existing:
            row.deleted_at = utc_now()
        await session.flush()

        for g in payload or []:
            row = StudentGuardian(
                admission_id=admission_id,
                institution_id=institution_id,
                relation=g.get("relation"),
                name=g["name"],
                occupation=g.get("occupation"),
                qualification=g.get("qualification"),
                annual_income=g.get("annual_income"),
                mobile_phone=g.get("mobile_phone"),
                land_phone=g.get("land_phone"),
                email=g.get("email"),
                pancard_no=g.get("pancard_no"),
                is_primary=bool(g.get("is_primary", False)),
            )
            session.add(row)
        await session.flush()

    @staticmethod
    async def _sync_addresses(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:

        if payload is None:
            return
        existing = (
            await session.execute(
                scope_select(select(StudentAddress), StudentAddress).where(
                    StudentAddress.admission_id == admission_id,
                    StudentAddress.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for row in existing:
            row.deleted_at = utc_now()
        await session.flush()

        for a in payload or []:
            row = StudentAddress(
                admission_id=admission_id,
                institution_id=institution_id,
                kind=a["kind"],
                house_no=a.get("house_no"),
                street=a.get("street"),
                city=a.get("city"),
                state_name=a.get("state_name"),
                country=a.get("country"),
                pincode=a.get("pincode"),
            )
            session.add(row)
        await session.flush()

    @staticmethod
    async def _sync_contacts(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:

        if payload is None:
            return
        existing = (
            await session.execute(
                scope_select(select(AdmissionContact), AdmissionContact).where(AdmissionContact.admission_id == admission_id)
            )
        ).scalars().all()
        for row in existing:
            await session.delete(row)
        await session.flush()

        for c in payload or []:
            row = AdmissionContact(
                admission_id=admission_id,
                institution_id=institution_id,
                kind=c["kind"],
                name=c.get("name"),
                phone=c.get("phone"),
                email=c.get("email"),
            )
            session.add(row)
        await session.flush()

    @staticmethod
    async def _sync_medical(
        session: AsyncSession, admission: Admission, data: dict[str, Any], institution_id: str | None
    ) -> None:
        admission_id = admission.id
        note_payload = data.get("medical_note")
        obs_payload = data.get("medical_observations")
        illness_payload = data.get("illness_records")

        # 1:1 medical note
        if note_payload is not None:
            existing_note = (
                await session.execute(
                    scope_select(select(StudentMedicalNote), StudentMedicalNote).where(
                        StudentMedicalNote.admission_id == admission_id,
                        StudentMedicalNote.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            notes_text = note_payload.get("notes") if isinstance(note_payload, dict) else None
            if existing_note is None:
                session.add(StudentMedicalNote(
                    admission_id=admission_id,
                    institution_id=institution_id,
                    notes=notes_text,
                ))
            else:
                existing_note.notes = notes_text
                existing_note.updated_at = utc_now()
            # D4 mirror to legacy flat field
            admission.medical_notes = notes_text

        # observations: soft-delete + reinsert
        if obs_payload is not None:
            existing_obs = (
                await session.execute(
                    scope_select(select(StudentMedicalObservation), StudentMedicalObservation).where(
                        StudentMedicalObservation.admission_id == admission_id,
                        StudentMedicalObservation.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            for row in existing_obs:
                row.deleted_at = utc_now()
            for o in obs_payload or []:
                observed_on = o.get("observed_on")
                if isinstance(observed_on, str) and observed_on:
                    try:
                        observed_on = date.fromisoformat(observed_on)
                    except ValueError:
                        observed_on = None
                session.add(StudentMedicalObservation(
                    admission_id=admission_id,
                    institution_id=institution_id,
                    observed_on=observed_on,
                    obs_type=o.get("obs_type"),
                    result=o.get("result"),
                ))

        # illness records: soft-delete + reinsert
        if illness_payload is not None:
            existing_ill = (
                await session.execute(
                    scope_select(select(StudentIllnessRecord), StudentIllnessRecord).where(
                        StudentIllnessRecord.admission_id == admission_id,
                        StudentIllnessRecord.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            for row in existing_ill:
                row.deleted_at = utc_now()
            for r in illness_payload or []:
                rec_on = r.get("recorded_on")
                if isinstance(rec_on, str) and rec_on:
                    try:
                        rec_on = date.fromisoformat(rec_on)
                    except ValueError:
                        rec_on = None
                rec_at = r.get("recorded_at")
                if isinstance(rec_at, str) and rec_at:
                    try:
                        parts = [int(p) for p in rec_at.split(":")]
                        rec_at = time(parts[0], parts[1], parts[2] if len(parts) > 2 else 0)
                    except Exception:
                        rec_at = None
                elif not isinstance(rec_at, time):
                    rec_at = None
                session.add(StudentIllnessRecord(
                    admission_id=admission_id,
                    institution_id=institution_id,
                    recorded_on=rec_on,
                    recorded_at=rec_at,
                    reported_by=r.get("reported_by"),
                    illness_details=r.get("illness_details"),
                    treatment_details=r.get("treatment_details"),
                    further_details=r.get("further_details"),
                    attachments=r.get("attachments") or [],
                ))
        await session.flush()

    @staticmethod
    async def _sync_office_use(
        session: AsyncSession, admission: Admission, payload: Any, institution_id: str | None
    ) -> None:
        if payload is None:
            return
        admission_id = admission.id
        existing = (
            await session.execute(
                scope_select(select(StudentOfficeUse), StudentOfficeUse).where(
                    StudentOfficeUse.admission_id == admission_id,
                    StudentOfficeUse.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        fields = {
            "admission_status": payload.get("admission_status"),
            "hostel_allotted": bool(payload.get("hostel_allotted", False)),
            "transport_allotted": bool(payload.get("transport_allotted", False)),
            "bus_route": payload.get("bus_route"),
            "stage": payload.get("stage"),
            "special_care": payload.get("special_care"),
            "declaration": payload.get("declaration"),
            "special_observations": payload.get("special_observations"),
            "special_instructions": payload.get("special_instructions"),
            "fee_adjustments": payload.get("fee_adjustments"),
            "remarks": payload.get("remarks") or [],
        }
        if existing is None:
            existing = StudentOfficeUse(admission_id=admission_id, institution_id=institution_id, **fields)
            session.add(existing)
        else:
            for k, v in fields.items():
                setattr(existing, k, v)
            existing.updated_at = utc_now()

        # flags: soft-delete + reinsert
        flags_payload = payload.get("flags")
        if flags_payload is not None:
            old_flags = (
                await session.execute(
                    scope_select(select(StudentOfficeFlag), StudentOfficeFlag).where(
                        StudentOfficeFlag.admission_id == admission_id,
                        StudentOfficeFlag.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            for row in old_flags:
                row.deleted_at = utc_now()
            for f in flags_payload or []:
                def _d(v):
                    if isinstance(v, str) and v:
                        try: return date.fromisoformat(v)
                        except ValueError: return None
                    return v if isinstance(v, date) else None
                session.add(StudentOfficeFlag(
                    admission_id=admission_id,
                    institution_id=institution_id,
                    particular=f.get("particular"),
                    kind=f.get("kind") or "approval",
                    approved=bool(f.get("approved", False)),
                    approval_date=_d(f.get("approval_date")),
                    issued_date=_d(f.get("issued_date")),
                    collected=bool(f.get("collected", False)),
                    collected_date=_d(f.get("collected_date")),
                    remarks=f.get("remarks"),
                ))
        await session.flush()

    @staticmethod
    async def _sync_documents(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:
        if payload is None:
            return
        existing = (
            await session.execute(
                scope_select(select(StudentDocument), StudentDocument).where(
                    StudentDocument.admission_id == admission_id,
                    StudentDocument.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for row in existing:
            row.deleted_at = utc_now()
        for d in payload or []:
            def _d(v):
                if isinstance(v, str) and v:
                    try: return date.fromisoformat(v)
                    except ValueError: return None
                return v if isinstance(v, date) else None
            key = d.get("attachment_key")
            if key is not None and not AdmissionService._valid_attachment_key(
                key, admission_id=admission_id, institution_id=institution_id, kind="documents"
            ):
                raise AdmissionError("Invalid document attachment_key for this admission")
            session.add(StudentDocument(
                admission_id=admission_id,
                institution_id=institution_id,
                received_on=_d(d.get("received_on")),
                document_title=d.get("document_title"),
                doc_type=d.get("doc_type"),
                received_by=d.get("received_by"),
                doc_location=d.get("doc_location"),
                collected_by=d.get("collected_by"),
                remarks=d.get("remarks"),
                attachment_key=key,
                attachment_name=d.get("attachment_name"),
                size_bytes=d.get("size_bytes"),
                returned_on=_d(d.get("returned_on")),
                returned_by=d.get("returned_by"),
                signature_thumb_taken=bool(d.get("signature_thumb_taken", False)),
            ))
        await session.flush()

    @staticmethod
    async def _sync_family_photos(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:
        if payload is None:
            return
        existing = (
            await session.execute(
                scope_select(select(StudentFamilyPhoto), StudentFamilyPhoto).where(
                    StudentFamilyPhoto.admission_id == admission_id,
                    StudentFamilyPhoto.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for row in existing:
            row.deleted_at = utc_now()
        for p in payload or []:
            key = p.get("attachment_key")
            if key is not None and not AdmissionService._valid_attachment_key(
                key, admission_id=admission_id, institution_id=institution_id, kind="family-photos"
            ):
                raise AdmissionError("Invalid family photo attachment_key for this admission")
            session.add(StudentFamilyPhoto(
                admission_id=admission_id,
                institution_id=institution_id,
                attachment_key=key,
                attachment_name=p.get("attachment_name"),
                content_type=p.get("content_type"),
                size_bytes=p.get("size_bytes"),
                sha256=p.get("sha256"),
                caption=p.get("caption"),
            ))
        await session.flush()

    @staticmethod
    async def _sync_siblings(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:
        if payload is None:
            return
        existing = (
            await session.execute(
                scope_select(select(StudentSibling), StudentSibling).where(
                    StudentSibling.admission_id == admission_id,
                    StudentSibling.deleted_at.is_(None),
                )
            )
        ).scalars().all()
        for row in existing:
            row.deleted_at = utc_now()
        await session.flush()

        for s in payload or []:
            row = StudentSibling(
                admission_id=admission_id,
                institution_id=institution_id,
                name=s["name"],
                relation=s.get("relation"),
                course_studying=s.get("course_studying"),
                institution=s.get("institution"),
            )
            session.add(row)
        await session.flush()

    @staticmethod
    async def _sync_notes(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None, *, recorded_by: str | None
    ) -> None:
        if payload is None:
            return
        # Append-only: insert notes without id; skip those with id (already persisted).
        for n in payload or []:
            if n.get("id"):
                continue
            row = StudentNote(
                admission_id=admission_id,
                institution_id=institution_id,
                note_text=n["note_text"],
                recorded_by=n.get("recorded_by") or recorded_by,
            )
            session.add(row)
        await session.flush()

    @staticmethod
    async def _sync_additional_info(
        session: AsyncSession, admission_id: str, payload: Any, institution_id: str | None
    ) -> None:
        from sqlalchemy import select

        from app.models.additional_info import StudentAdditionalInfo

        if payload is None:
            return
        existing = (
            await session.execute(
                scope_select(select(StudentAdditionalInfo), StudentAdditionalInfo).where(StudentAdditionalInfo.admission_id == admission_id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            for key, val in payload.items():
                if hasattr(existing, key):
                    setattr(existing, key, val)
            await session.flush()
            return
        row = StudentAdditionalInfo(admission_id=admission_id, institution_id=institution_id, **payload)
        session.add(row)
        await session.flush()

    @staticmethod
    def _populate_legacy_mirrors(admission: Admission, data: dict[str, Any]) -> None:
        """D4 - keep flat admission fields as read mirrors of typed children.

        Only fills a mirror when the caller did not supply the flat value; the
        typed child tables remain canonical on write.
        """
        guardians = data.get("guardians")
        if guardians:
            primary = next((g for g in guardians if g.get("is_primary")), guardians[0])
            if not data.get("guardian_name"):
                admission.guardian_name = primary.get("name")
            if not data.get("guardian_relation"):
                admission.guardian_relation = primary.get("relation")
            if not data.get("guardian_phone"):
                admission.guardian_phone = primary.get("mobile_phone")
            if not data.get("guardian_email"):
                admission.guardian_email = primary.get("email")
            if not data.get("guardian_occupation"):
                admission.guardian_occupation = primary.get("occupation")

        addresses = data.get("addresses")
        if addresses:
            correspondence = next((a for a in addresses if a.get("kind") == "correspondence"), None)
            if correspondence:
                if not data.get("address"):
                    parts = [correspondence.get("house_no"), correspondence.get("street")]
                    admission.address = ", ".join(str(p) for p in parts if p) or None
                if not data.get("city"):
                    admission.city = correspondence.get("city")
                if not data.get("state_name"):
                    admission.state_name = correspondence.get("state_name")
                if not data.get("pincode"):
                    admission.pincode = correspondence.get("pincode")

__all__ = [
    "AdmissionError",
    "AdmissionNotFoundError",
    "AdmissionService",
    "AdmissionStateError",
]

