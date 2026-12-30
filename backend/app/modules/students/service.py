import logging
from datetime import UTC

from sqlalchemy import func, select

from app.core.database import bind_session_tenant, get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.admission import Admission
from app.models.attendance_session import AttendanceSummary
from app.models.department import Department, Section
from app.models.enrollment import Enrollment
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.common.hydration_base import invalidate_hydration_cache
from app.services.notification_service import NotificationService

logger = logging.getLogger(__name__)

class StudentService:
    @staticmethod
    async def list_students(
        limit: int = 100,
        offset: int = 0,
        department: str | None = None,
        section: str | None = None,
        resource_ids: set[str] | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            admission_context = (
                select(
                    Admission.admission_no,
                    Admission.guardian_name,
                    Admission.guardian_phone,
                    Admission.gender,
                    Admission.dob,
                )
                .where(
                    Admission.student_id == User.id,
                    Admission.institution_id == User.institution_id,
                    Admission.deleted_at.is_(None),
                )
                .order_by(Admission.enrolled_at.desc(), Admission.created_at.desc())
                .limit(1)
                .correlate(User)
                .scalar_subquery()
            )
            admission_no = admission_context.with_only_columns(Admission.admission_no).scalar_subquery()
            guardian_name = admission_context.with_only_columns(Admission.guardian_name).scalar_subquery()
            guardian_phone = admission_context.with_only_columns(Admission.guardian_phone).scalar_subquery()
            admission_gender = admission_context.with_only_columns(Admission.gender).scalar_subquery()
            admission_dob = admission_context.with_only_columns(Admission.dob).scalar_subquery()
            stmt = (
                scope_select(select(
                    User.id.label("student_id"),
                    User.name,
                    User.email,
                    User.auth_status,
                    User.phone,
                    admission_no.label("admission_no"),
                    guardian_name.label("guardian_name"),
                    guardian_phone.label("guardian_phone"),
                    StudentProfile.class_level,
                    func.coalesce(StudentProfile.dob, admission_dob).label("dob"),
                    func.coalesce(StudentProfile.gender, admission_gender).label("gender"),
                    StudentProfile.roll_number,
                    StudentProfile.section_id,
                    StudentProfile.department_id,
                    StudentProfile.year,
                    StudentProfile.father_name,
                    StudentProfile.photo_url,
                    StudentProfile.village,
                    StudentProfile.category,
                    Department.name.label("department_name"),
                    Section.name.label("section_name"),
                ), User)
                .join(StudentProfile, User.id == StudentProfile.user_id, isouter=True)
                .join(Department, StudentProfile.department_id == Department.id, isouter=True)
                .join(Section, StudentProfile.section_id == Section.id, isouter=True)
                .where(User.role == "student", User.is_active == True)
                .where(
                    StudentProfile.department_id == department
                    if department else True
                )
                .where(
                    StudentProfile.section_id == section
                    if section else True
                )
                .where(
                    StudentProfile.department_id.in_(resource_ids)
                    if resource_ids else True
                )
            )
            from app.core.tenancy.campus_scope import student_user_clause

            campus_cond = student_user_clause()
            if campus_cond is not None:
                stmt = stmt.where(campus_cond)
            stmt = (
                stmt
                .order_by(StudentProfile.roll_number)
                .offset(offset)
                .limit(limit)
            )
            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": row.student_id,
                    "student_id": row.student_id,
                    "name": row.name,
                    "full_name": row.name,
                    "email": row.email,
                    "admission_no": row.admission_no,
                    "guardian_name": row.guardian_name,
                    "guardian_phone": row.guardian_phone,
                    "class_level": row.class_level,
                    "dob": row.dob.isoformat() if row.dob else None,
                    "gender": row.gender,
                    "roll_number": row.roll_number or "",
                    "department_id": row.department_id,
                    "department": row.department_name,
                    "section_id": row.section_id,
                    "section": row.section_name,
                    "year": row.year,
                    "status": row.auth_status or "pending",
                    "phone": row.phone,
                    "father_name": row.father_name,
                    "photo_url": row.photo_url,
                    "village": row.village,
                    "category": row.category,
                }
                for row in rows
            ]

    @staticmethod
    async def get_student(student_id: str) -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    User.id.label("student_id"),
                    User.name,
                    User.email,
                    User.auth_status,
                    User.is_active,
                    User.phone,
                    StudentProfile.roll_number,
                    StudentProfile.section_id,
                    StudentProfile.department_id,
                    StudentProfile.year,
                    StudentProfile.enrollment_year,
                    StudentProfile.updated_at.label("profile_updated_at"),
                    StudentProfile.dob,
                    StudentProfile.gender,
                    StudentProfile.personal_email,
                    StudentProfile.father_name,
                    StudentProfile.father_phone,
                    StudentProfile.permanent_address,
                    StudentProfile.admission_type,
                    StudentProfile.entrance_rank,
                    StudentProfile.ssc_school,
                    StudentProfile.ssc_score,
                    StudentProfile.ssc_passout_year,
                    StudentProfile.inter_college,
                    StudentProfile.inter_score,
                    StudentProfile.inter_passout_year,
                    StudentProfile.diploma_college,
                    StudentProfile.diploma_score,
                    StudentProfile.diploma_passout_year,
                    StudentProfile.btech_cgpa,
                    StudentProfile.backlogs_count,
                    StudentProfile.photo_url,
                    StudentProfile.village,
                    StudentProfile.category,
                    Department.name.label("department_name"),
                    Section.name.label("section_name"),
                ), User)
                .join(StudentProfile, User.id == StudentProfile.user_id, isouter=True)
                .join(Department, StudentProfile.department_id == Department.id, isouter=True)
                .join(Section, StudentProfile.section_id == Section.id, isouter=True)
                .where(
                    (User.id == student_id)
                    | (func.lower(StudentProfile.roll_number) == student_id.lower()),
                    User.role == "student",
                )
            )
            from app.core.tenancy.campus_scope import student_user_clause

            campus_cond = student_user_clause()
            if campus_cond is not None:
                stmt = stmt.where(campus_cond)
            row = (await session.execute(stmt)).one_or_none()
            if not row:
                return None

            enroll_stmt = scope_select(select(
                Enrollment.course_code,
                Enrollment.section_id,
                Enrollment.academic_year,
                Enrollment.semester,
                Enrollment.status,
            ), Enrollment).where(Enrollment.student_id == student_id, Enrollment.status == "active")
            enrollments = (await session.execute(enroll_stmt)).all()

            avg_stmt = select(func.avg(AttendanceSummary.attendance_percentage)).where(
                AttendanceSummary.student_id == student_id
            )
            avg_pct = (await session.execute(avg_stmt)).scalar() or 0

            # Read-only admission & committed-fee context (single source of truth:
            # the admission record created by unified intake).
            admission_context = None
            try:
                from app.models.admission import Admission
                from app.models.fee import FeeStructure

                adm_stmt = (
                    scope_select(
                        select(
                            Admission.admission_no,
                            Admission.application_no,
                            Admission.fee_structure_id,
                            Admission.fee_selected_at,
                            Admission.admission_date,
                            Admission.state,
                            FeeStructure.name.label("fee_structure_name"),
                        ),
                        Admission,
                    )
                    .outerjoin(FeeStructure, Admission.fee_structure_id == FeeStructure.id)
                    .where(Admission.student_id == row.student_id)
                    .order_by(Admission.enrolled_at.desc())
                    .limit(1)
                )
                arow = (await session.execute(adm_stmt)).first()
                if arow is not None:
                    admission_context = {
                        "admission_no": arow.admission_no,
                        "application_no": arow.application_no,
                        "fee_structure_id": arow.fee_structure_id,
                        "fee_structure_name": arow.fee_structure_name,
                        "fee_selected_at": arow.fee_selected_at,
                        "admission_date": arow.admission_date,
                        "state": arow.state,
                    }
            except Exception:
                logger.exception("could not load admission context for student %s", row.student_id)

            return {
                "id": row.student_id,
                "name": row.name,
                "email": row.email,
                "roll_number": row.roll_number or "",
                "department_id": row.department_id,
                "department": row.department_name,
                "section_id": row.section_id,
                "section": row.section_name,
                "year": row.year,
                "enrollment_year": row.enrollment_year,
                "updated_at": row.profile_updated_at,
                "status": row.auth_status or "pending",
                "is_active": row.is_active,
                "attendance_percentage": round(float(avg_pct), 1),
                "phone": row.phone,
                "dob": row.dob,
                "gender": row.gender,
                "personal_email": row.personal_email,
                "father_name": row.father_name,
                "father_phone": row.father_phone,
                "permanent_address": row.permanent_address,
                "admission_type": row.admission_type,
                "entrance_rank": row.entrance_rank,
                "ssc_school": row.ssc_school,
                "ssc_score": row.ssc_score,
                "ssc_passout_year": row.ssc_passout_year,
                "inter_college": row.inter_college,
                "inter_score": row.inter_score,
                "inter_passout_year": row.inter_passout_year,
                "diploma_college": row.diploma_college,
                "diploma_score": row.diploma_score,
                "diploma_passout_year": row.diploma_passout_year,
                "btech_cgpa": row.btech_cgpa,
                "backlogs_count": row.backlogs_count,
                "photo_url": row.photo_url,
                "village": row.village,
                "category": row.category,
                "admission_context": admission_context,
                "enrollments": [
                    {
                        "course_code": e.course_code,
                        "section_id": e.section_id,
                        "academic_year": e.academic_year,
                        "semester": e.semester,
                        "status": e.status,
                    }
                    for e in enrollments
                ],
            }

    @staticmethod
    async def create_student(
        data: dict, *, actor_id: str = "", institution_id: str = ""
    ) -> dict:
        """Create a student with one-time credentials, tenant-scoped by design."""
        import secrets
        import string

        from firebase_admin import auth as firebase_auth

        from app.services.admin.board_admin_service import BoardAdminService

        factory = get_session_factory()
        fb_uid: str | None = None
        async with factory() as session:
            from app.core.identity import student_identity

            roll = data["roll_number"].upper()
            # The identity is derived from the tenant, never from a literal
            # school domain, so two schools can both have a "26-001".
            user_id, email_domain = await student_identity(session, roll)
            email = user_id

            existing_user = guard_fetch_or_none(await session.get(User, user_id))
            if existing_user:
                raise ValueError("STUDENT_EXISTS")

            alphabet = string.ascii_letters + string.digits
            temp_password = "".join(secrets.choice(alphabet) for _ in range(12))
            try:
                fb_user = firebase_auth.create_user(
                    email=email, password=temp_password, display_name=data["name"],
                )
                fb_uid = fb_user.uid
            except firebase_auth.EmailAlreadyExistsError as exc:
                # Never adopt a Firebase identity that may belong elsewhere.
                raise ValueError("STUDENT_EXISTS") from exc
            except Exception as exc:
                raise ValueError(f"FIREBASE_CREATION_FAILED: {exc}") from exc
            if not BoardAdminService._verify_firebase_credentials(email, temp_password):
                firebase_auth.delete_user(fb_uid)
                fb_uid = None
                raise ValueError("CREDENTIAL_VERIFICATION_FAILED")

            try:
                user = User(
                    id=user_id,
                    email=email,
                    role="student",
                    institution_id=institution_id or None,
                    firebase_uid=fb_uid,
                    name=data["name"],
                    phone=data.get("phone"),
                    auth_status="pending",
                    first_login_completed=False,
                    is_test_account=False,
                    is_active=True,
                )
                session.add(user)

                from app.core.tenancy.audit import record_tenant_audit
                from app.core.tenancy.repository import stamp_if_context

                await record_tenant_audit(
                    session, institution_id=institution_id or "", actor_id=actor_id,
                    action="STUDENT_CREATED", target_id=user_id,
                    detail={"email": email, "roll_number": roll},
                )

                sp = StudentProfile(
                    user_id=user_id,
                    roll_number=roll,
                    department_id=data.get("department_id"),
                    section_id=data.get("section_id"),
                    year=data.get("year"),
                    enrollment_year=data.get("enrollment_year"),
                    dob=data.get("dob"),
                    gender=data.get("gender"),
                    personal_email=data.get("personal_email"),
                    father_name=data.get("father_name"),
                    father_phone=data.get("father_phone"),
                    permanent_address=data.get("permanent_address"),
                    admission_type=data.get("admission_type"),
                    entrance_rank=data.get("entrance_rank"),
                    ssc_school=data.get("ssc_school"),
                    ssc_score=data.get("ssc_score"),
                    ssc_passout_year=data.get("ssc_passout_year"),
                    inter_college=data.get("inter_college"),
                    inter_score=data.get("inter_score"),
                    inter_passout_year=data.get("inter_passout_year"),
                    diploma_college=data.get("diploma_college"),
                    diploma_score=data.get("diploma_score"),
                    diploma_passout_year=data.get("diploma_passout_year"),
                    btech_cgpa=data.get("btech_cgpa"),
                    backlogs_count=data.get("backlogs_count"),
                    photo_url=data.get("photo_url"),
                    village=data.get("village"),
                    category=data.get("category"),
                )
                stamp_if_context(sp)
                session.add(sp)
                await session.commit()
            except Exception:
                if fb_uid:
                    try:
                        firebase_auth.delete_user(fb_uid)
                    except Exception:
                        logger.exception("could not roll back Firebase user %s", fb_uid)
                raise

            # Admission → identity card. This session came from the factory
            # directly (no request TenantContext), so bind it to the student's
            # tenant before any RLS-protected card write. The student is already
            # committed: a provisioning failure must never roll back admission.
            await bind_session_tenant(session, user.institution_id)
            await StudentService._issue_card_after_admission(session, user)

        logger.info("Created student %s (%s)", user_id, roll)
        return {
            "id": user_id, "roll_number": roll, "name": data["name"],
            "email": email, "temporary_password": temp_password,
        }

    @staticmethod
    async def _issue_card_after_admission(session, user: User) -> None:
        """Best-effort automatic order + issue through the shared card engine."""
        try:
            from sqlalchemy import select

            from app.models.id_card import IdCardTemplate
            from app.modules.id_cards.config import IdCardConfig
            from app.modules.id_cards.engine import IdentityCardEngine
            from app.modules.id_cards.schemas import OrderCreate
            from app.modules.id_cards.service import get_config

            institution_id = user.institution_id
            if not institution_id:
                return
            config = await get_config(session, institution_id)
            audience = (
                "student_floral"
                if "student_floral" in config.enabled_audiences
                else config.enabled_audiences[0]
            )
            template = (
                await session.execute(
                    select(IdCardTemplate)
                    .where(
                        IdCardTemplate.institution_id == institution_id,
                        IdCardTemplate.audience == audience,
                        IdCardTemplate.enabled.is_(True),
                    )
                    .order_by(IdCardTemplate.version.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if template is None:
                logger.info("No %s card template for %s; card not auto-issued", audience, institution_id)
                return

            order = await IdentityCardEngine.book_order(
                session,
                institution_id,
                OrderCreate(
                    template_id=template.id,
                    person_id=user.id,
                    person_role="student",
                    source="ADMISSION",
                    created_by=None,
                ),
                config,
            )
            await IdentityCardEngine.issue(session, institution_id, order.id, config=config)
            await session.commit()
            logger.info("Auto-issued admission card for %s (order %s)", user.id, order.id_code)
        except Exception as exc:  # admission is already committed — never fail it
            await session.rollback()
            logger.warning("Admission card auto-issue skipped for %s: %s", user.id, exc)

    @staticmethod
    async def update_student(student_id: str, data: dict) -> None:
        data = dict(data)
        expected = data.pop("expected_updated_at", None)
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, student_id))
            if not user or user.role != "student":
                raise ValueError("STUDENT_NOT_FOUND")

            if "name" in data:
                user.name = data["name"]
            if "phone" in data:
                user.phone = data["phone"]

            sp_stmt = scope_select(select(StudentProfile), StudentProfile).where(StudentProfile.user_id == student_id)
            sp = (await session.execute(sp_stmt)).scalar_one_or_none()

            if sp is None:
                # STUDENT-005: a name-only commit that silently drops every
                # profile edit is not a successful update.
                raise ValueError("STUDENT_PROFILE_NOT_FOUND")

            if sp:
                # ADMIN-004: refuse a stale save rather than silently
                # overwriting a newer version of this profile.
                if expected is not None and sp.updated_at is not None:
                    loaded = expected.replace(tzinfo=None) if expected.tzinfo else expected
                    current = sp.updated_at.replace(tzinfo=None) if sp.updated_at.tzinfo else sp.updated_at
                    if current != loaded:
                        raise ValueError("VERSION_CONFLICT")

                # Update base profile
                if "section_id" in data:
                    sp.section_id = data["section_id"]
                if "roll_number" in data:
                    sp.roll_number = data["roll_number"]
                if "department_id" in data:
                    sp.department_id = data["department_id"]
                if "year" in data:
                    sp.year = int(data["year"]) if data["year"] is not None else None
                if "enrollment_year" in data:
                    sp.enrollment_year = (
                        int(data["enrollment_year"])
                        if data["enrollment_year"] is not None
                        else None
                    )

                # Update extended profile fields
                for field in [
                    "dob",
                    "gender",
                    "personal_email",
                    "father_name",
                    "father_phone",
                    "permanent_address",
                    "admission_type",
                    "entrance_rank",
                    "ssc_school",
                    "ssc_score",
                    "ssc_passout_year",
                    "inter_college",
                    "inter_score",
                    "inter_passout_year",
                    "diploma_college",
                    "diploma_score",
                    "diploma_passout_year",
                    "btech_cgpa",
                    "backlogs_count",
                    "photo_url",
                    "village",
                    "category",
                ]:
                    if field in data:
                        setattr(sp, field, data[field])

            await session.commit()

        await invalidate_hydration_cache("student", student_id)
        await NotificationService.send_silent_sync_ping(student_id)
        logger.info("Updated student %s: %s", student_id, data)

    @staticmethod
    async def _accessible_student_ids(session, student_ids: list[str]) -> set[str]:
        """Student ids that exist in this tenant and the active campus scope."""
        from app.core.tenancy.campus_scope import campus_filter_ids
        from app.models.admission import Admission
        from app.models.student_profile import StudentProfile

        ids = list(dict.fromkeys(s for s in student_ids if s))
        if not ids:
            return set()
        rows = set(
            (
                await session.execute(
                    scope_select(
                        select(StudentProfile.user_id).where(StudentProfile.user_id.in_(ids)),
                        StudentProfile,
                    )
                )
            ).scalars().all()
        )
        campus_ids = campus_filter_ids()
        if campus_ids is not None:
            # Admission reads are campus-scoped by the session hook.
            admitted = set(
                (
                    await session.execute(
                        select(Admission.student_id).where(
                            Admission.student_id.in_(ids),
                            Admission.deleted_at.is_(None),
                        )
                    )
                ).scalars().all()
            )
            rows &= admitted
        return rows

    @staticmethod
    async def _accessible_section(session, section_id: str):
        from app.models.department import Section

        return (
            await session.execute(
                scope_select(select(Section).where(Section.id == section_id), Section)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def allot_section(student_ids: list[str], section_id: str) -> int:
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import update

            from app.models.admission import Admission
            from app.models.student_profile import StudentProfile

            section = await StudentService._accessible_section(session, section_id)
            if section is None:
                raise ValueError("SECTION_NOT_FOUND")
            accessible = await StudentService._accessible_student_ids(session, student_ids)
            if len(accessible) != len(set(student_ids)):
                raise ValueError("STUDENT_NOT_FOUND")
            target = list(accessible)
            stmt = (
                update(StudentProfile)
                .where(StudentProfile.user_id.in_(target))
                .values(section_id=section.id)
            )
            result = await session.execute(stmt)
            # Keep the admission mirror in step with the student profile.
            await session.execute(
                update(Admission).where(
                    Admission.student_id.in_(target),
                    Admission.institution_id == section.institution_id,
                    Admission.state == "student",
                ).values(section_id=section.id)
            )
            await session.commit()
            return result.rowcount

    @staticmethod
    async def swap_sections(student_id: str, other_student_id: str) -> None:
        """Swap two students' sections (profiles + admission mirror) atomically."""
        if student_id == other_student_id:
            raise ValueError("SAME_STUDENT")
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import update

            from app.models.admission import Admission
            from app.models.student_profile import StudentProfile

            accessible = await StudentService._accessible_student_ids(
                session, [student_id, other_student_id]
            )
            if accessible != {student_id, other_student_id}:
                raise ValueError("STUDENT_NOT_FOUND")
            profiles = {
                row.user_id: row
                for row in (
                    await session.execute(
                        scope_select(
                            select(StudentProfile).where(
                                StudentProfile.user_id.in_([student_id, other_student_id])
                            ),
                            StudentProfile,
                        )
                    )
                ).scalars().all()
            }
            first = profiles.get(student_id)
            second = profiles.get(other_student_id)
            if first is None or second is None:
                raise ValueError("STUDENT_NOT_FOUND")
            if not first.section_id or not second.section_id:
                raise ValueError("SECTION_NOT_FOUND")
            if first.section_id == second.section_id:
                raise ValueError("SAME_SECTION")
            sec_one = await StudentService._accessible_section(session, first.section_id)
            sec_two = await StudentService._accessible_section(session, second.section_id)
            if sec_one is None or sec_two is None:
                raise ValueError("SECTION_NOT_FOUND")
            if sec_one.academic_year != sec_two.academic_year:
                raise ValueError("SECTION_MISMATCH")
            if sec_one.class_level and sec_two.class_level and sec_one.class_level != sec_two.class_level:
                raise ValueError("SECTION_MISMATCH")

            first.section_id, second.section_id = sec_two.id, sec_one.id
            institution_id = sec_one.institution_id
            for sid, target_section_id in (
                (student_id, sec_two.id),
                (other_student_id, sec_one.id),
            ):
                await session.execute(
                    update(Admission).where(
                        Admission.student_id == sid,
                        Admission.institution_id == institution_id,
                        Admission.state == "student",
                    ).values(section_id=target_section_id)
                )
            await session.commit()

    @staticmethod
    async def allot_roll_numbers(assignments: list[dict]) -> int:
        factory = get_session_factory()
        async with factory() as session:
            from app.models.admission import Admission
            from app.models.student_profile import StudentProfile
            count = 0
            for a in assignments:
                sid = a.get("student_id")
                roll = a.get("roll_number")
                if sid and roll:
                    from sqlalchemy import update
                    stmt = update(StudentProfile).where(
                        StudentProfile.user_id == sid
                    ).values(roll_number=roll)
                    await session.execute(stmt)
                    await session.execute(
                        update(Admission).where(
                            Admission.student_id == sid,
                            Admission.state == "student",
                        ).values(roll_number=roll)
                    )
                    count += 1
            await session.commit()
            return count

    @staticmethod
    async def delete_student(student_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, student_id))
            if not user:
                raise ValueError("STUDENT_NOT_FOUND")
            # Tenancy-owned scope: a student is a user with a StudentProfile,
            # regardless of the label the institution gave their role.
            owns_profile = (
                await session.execute(
                    scope_select(select(StudentProfile.id), StudentProfile).where(
                        StudentProfile.user_id == student_id
                    )
                )
            ).first()
            if owns_profile is None:
                raise ValueError("STUDENT_NOT_FOUND")

            # Soft delete by marking inactive and recording deleted_at
            user.is_active = False
            sp_stmt = scope_select(select(StudentProfile), StudentProfile).where(StudentProfile.user_id == student_id)
            sp = (await session.execute(sp_stmt)).scalar_one_or_none()
            if sp:
                from datetime import datetime, timezone

                sp.deleted_at = datetime.now(UTC)

            await session.commit()
            logger.info("Archived student user %s", student_id)

    @staticmethod
    async def reset_device(student_id: str, admin_uid: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            from app.models.department import Device

            stmt = scope_select(select(Device), Device).where(Device.user_id == student_id, Device.status == "active")
            devices = (await session.execute(stmt)).scalars().all()
            for d in devices:
                d.status = "inactive"
                d.fcm_token = None
            await session.commit()
            logger.info("Device reset for %s by admin %s", student_id, admin_uid)

    @staticmethod
    async def toggle_status(user_id: str, current_status: str, admin_uid: str) -> str:
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, user_id))
            if not user:
                raise ValueError("USER_NOT_FOUND")
            # STUDENT-004: this endpoint is student-scoped by the presence of
            # a StudentProfile (tenancy-owned), NOT by a hardcoded role string.
            # Institutions define their own role names, and student/faculty may
            # be the same person with a custom label.
            owns_profile = (
                await session.execute(
                    scope_select(
                        select(StudentProfile.id), StudentProfile
                    ).where(StudentProfile.user_id == user_id)
                )
            ).first()
            if owns_profile is None:
                raise ValueError("NOT_A_STUDENT")

            # The caller's stale view must agree with the stored state.
            if current_status:
                expected_active = current_status.lower() in ("active", "unblocked", "true")
                if expected_active != bool(user.is_active):
                    raise ValueError("STALE_STATUS")

            was_active = bool(user.is_active)
            user.is_active = not was_active
            if user.is_active:
                # Reactivation must clear the archive stamp too, otherwise the
                # student appears in admin lists but vanishes from reports.
                sp_stmt = scope_select(select(StudentProfile), StudentProfile).where(
                    StudentProfile.user_id == user_id
                )
                sp = (await session.execute(sp_stmt)).scalar_one_or_none()
                if sp:
                    sp.deleted_at = None
            await session.commit()

            new_label = "blocked" if not user.is_active else "unblocked"
            logger.info("Account %s for %s by admin %s", new_label, user_id, admin_uid)
            return new_label
