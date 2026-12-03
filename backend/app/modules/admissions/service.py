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
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.identity import student_identity
from app.core.outbox import Outbox
from app.core.settings import get_setting
from app.core.tenancy.context import get_tenant_context
from app.core.tenancy.repository import guard_fetch_or_none, scope_select, stamp_instance
from app.core.time import now
from app.core.workflow import WorkflowEngine
from app.models.admission import Admission
from app.models.department import Section
from app.models.user import User
from app.services.system.document_series_service import DocumentSeriesService

logger = logging.getLogger(__name__)

WORKFLOW_CODE = "admission.approval"
APPLICATION_SERIES = "application"
ADMISSION_SERIES = "admission"

class AdmissionError(Exception):
    """Base class for admission failures."""

class AdmissionNotFoundError(AdmissionError):
    """No admission matched."""

class AdmissionStateError(AdmissionError):
    """The requested operation is not legal in the current state."""

class AdmissionService:
    """Stateless helpers over the admissions table."""

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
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
    def _serialize(row: Admission) -> dict[str, Any]:
        return {
            "id": row.id,
            "application_no": row.application_no,
            "admission_no": row.admission_no,
            "state": row.state,
            "student_name": row.student_name,
            "surname": row.surname,
            "full_name": row.full_name,
            "house_name": row.house_name,
            "dob": row.dob.isoformat() if row.dob else None,
            "gender": row.gender,
            "guardian_name": row.guardian_name,
            "guardian_relation": row.guardian_relation,
            "guardian_phone": row.guardian_phone,
            "guardian_email": row.guardian_email,
            "previous_school": row.previous_school,
            "previous_class": row.previous_class,
            "previous_percentage": row.previous_percentage,
            "source": row.source,
            "counsellor": row.counsellor,
            "programme_id": row.programme_id,
            "campus_id": row.campus_id,
            "section_id": row.section_id,
            "roll_number": row.roll_number,
            "batch_year": row.batch_year,
            "admission_type": row.admission_type,
            "fee_structure_id": row.fee_structure_id,
            "student_id": row.student_id,
            "enrolled_at": row.enrolled_at.isoformat() if row.enrolled_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    # ------------------------------------------------------------------
    # Stage 0 - enquiry
    # ------------------------------------------------------------------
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
        fiscal = await AdmissionService._fiscal_key(session)
        scope = await AdmissionService._series_scope(session, campus_id)
        prefix = str(
            await get_setting("application_number_prefix", session=session) or "APP"
        )

        # The number is taken inside the same transaction as the row, so a
        # rollback returns it to the series and the sequence stays gapless.
        application_no = await DocumentSeriesService.next_number(
            series_key=APPLICATION_SERIES,
            scope_chain=scope,
            fiscal_key=fiscal,
            prefix=prefix,
            session=session,
        )

        admission = Admission(
            application_no=application_no,
            state="draft",
            workflow_code=WORKFLOW_CODE,
            student_name=name,
            surname=data.get("surname"),
            full_name=data.get("full_name"),
            house_name=data.get("house_name"),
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
            batch_year=data.get("batch_year"),
            academic_year=data.get("academic_year"),
            batch_id=data.get("batch_id"),
            admission_type=data.get("admission_type"),
            created_by=created_by,
        )
        stamp_instance(admission)
        session.add(admission)
        await session.flush()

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

        logger.info(
            "admission enquiry created: %s (%s)", admission.application_no, admission.id
        )
        return AdmissionService._serialize(admission)

    # ------------------------------------------------------------------
    # Update (draft edit)
    # ------------------------------------------------------------------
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
    async def _update_enquiry_in(
        session: AsyncSession,
        admission_id: str,
        data: dict[str, Any],
        *,
        actor_id: str | None,
    ) -> dict[str, Any]:
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        if admission.state not in ("draft", "registered"):
            raise AdmissionStateError(
                f"Cannot edit an admission in state {admission.state!r}"
            )

        name = (data.get("student_name") or "").strip()
        if not name:
            raise AdmissionError("student_name is required")

        admission.student_name = name
        admission.surname = data.get("surname")
        admission.full_name = data.get("full_name")
        admission.house_name = data.get("house_name")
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

        await session.flush()
        logger.info("admission enquiry updated: %s (%s)", admission.application_no, admission.id)
        return AdmissionService._serialize(admission)

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    @staticmethod
    async def get(session: AsyncSession, admission_id: str) -> dict[str, Any] | None:
        row = (
            await session.execute(
                scope_select(
                    select(Admission).where(Admission.id == admission_id), Admission
                )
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
        return out

    @staticmethod
    async def list_admissions(
        session: AsyncSession,
        *,
        state: str | None = None,
        campus_id: str | None = None,
        section_id: str | None = None,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        stmt = scope_select(select(Admission), Admission)
        if state:
            stmt = stmt.where(Admission.state == state)
        if campus_id:
            stmt = stmt.where(Admission.campus_id == campus_id)
        if section_id:
            stmt = stmt.where(Admission.section_id == section_id)
        if search:
            like = f"%{search.strip()}%"
            stmt = stmt.where(
                Admission.student_name.ilike(like)
                | Admission.application_no.ilike(like)
                | Admission.admission_no.ilike(like)
                | Admission.guardian_phone.ilike(like)
            )

        count_stmt = scope_select(
            select(func.count()).select_from(Admission), Admission
        )
        if state:
            count_stmt = count_stmt.where(Admission.state == state)
        if campus_id:
            count_stmt = count_stmt.where(Admission.campus_id == campus_id)
        if section_id:
            count_stmt = count_stmt.where(Admission.section_id == section_id)
        total = int((await session.execute(count_stmt)).scalar() or 0)

        rows = (
            await session.execute(
                stmt.order_by(Admission.created_at.desc()).limit(limit).offset(offset)
            )
        ).scalars().all()
        return [AdmissionService._serialize(r) for r in rows], total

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
        if not admission.workflow_instance_id:
            raise AdmissionStateError("Admission has no workflow instance")

        if action == "agree_fee" and not fee_structure_id:
            raise AdmissionError("agree_fee requires fee_structure_id")

        result = await WorkflowEngine.act(
            instance_id=admission.workflow_instance_id,
            action=action,
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            comment=comment,
            session=session,
        )

        # Keep the mirror in step with the workflow - the workflow is truth.
        admission.state = result["state"]
        if action == "agree_fee":
            admission.fee_structure_id = fee_structure_id
            admission.fee_selected_at = datetime.now(UTC)
        if action == "approve":
            admission.approved_by = actor_id
            admission.approved_at = datetime.now(UTC)
        await session.flush()

        out = AdmissionService._serialize(admission)
        out["action"] = action
        out["state"] = result["state"]
        return out

    # ------------------------------------------------------------------
    # Stage 3 - enrolment
    # ------------------------------------------------------------------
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
    async def _enrol_in(
        session: AsyncSession,
        *,
        admission_id: str,
        roll_number: str,
        academic_year: str,
        semester: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
    ) -> dict[str, Any]:
        admission = (
            await session.execute(
                scope_select(select(Admission).where(Admission.id == admission_id), Admission)
            )
        ).scalar_one_or_none()
        if admission is None:
            raise AdmissionNotFoundError(f"No admission {admission_id!r}")
        if admission.state != "approved":
            raise AdmissionStateError(
                f"Only an approved admission can be enrolled (state={admission.state!r})"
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

        roll = roll_number.strip().upper()
        scope = await AdmissionService._series_scope(session, admission.campus_id)
        fiscal = await AdmissionService._fiscal_key(session)
        prefix = str(
            await get_setting("admission_number_prefix", session=session) or "ADM"
        )
        admission_no = await DocumentSeriesService.next_number(
            series_key=ADMISSION_SERIES,
            scope_chain=scope,
            fiscal_key=fiscal,
            prefix=prefix,
            session=session,
        )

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
            department_id=None,
            program_id=admission.programme_id,
            year=admission.batch_year,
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
        admission.enrolled_at = datetime.now(UTC)

        # Move the workflow to its terminal "student" state. The workflow is
        # the authority; the mirror (admission.state) follows.
        try:
            result = await WorkflowEngine.act(
                instance_id=admission.workflow_instance_id,
                action="enrol",
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                session=session,
            )
            admission.state = result["state"]
        except Exception as exc:
            logger.warning("workflow enrol transition failed: %s", exc)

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

        # One event, many subscribers. Nothing else is called by hand.
        #
        # Dispatched inline rather than left pending: the office clerk needs
        # the onboarding checklist the moment the student is enrolled. A
        # failing subscriber does not roll back the enrolment - the error is
        # recorded on the event and a later dispatch retries it.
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
                "programme_id": admission.programme_id,
                "campus_id": admission.campus_id,
                "fee_structure_id": admission.fee_structure_id,
                "guardian_phone": admission.guardian_phone,
                "guardian_email": admission.guardian_email,
            },
            dedupe_key=f"admission.committed:{admission.id}",
        )

        logger.info(
            "admission enrolled: %s -> student %s (%s)",
            admission_no,
            user_id,
            admission.id,
        )
        out = AdmissionService._serialize(admission)
        out["student_id"] = user_id
        out["admission_no"] = admission_no
        return out

__all__ = [
    "AdmissionError",
    "AdmissionNotFoundError",
    "AdmissionService",
    "AdmissionStateError",
]
