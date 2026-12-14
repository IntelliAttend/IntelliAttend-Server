import logging
from datetime import UTC

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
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
            stmt = (
                scope_select(select(
                    User.id.label("student_id"),
                    User.name,
                    User.email,
                    User.auth_status,
                    StudentProfile.roll_number,
                    StudentProfile.section_id,
                    StudentProfile.department_id,
                    StudentProfile.year,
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
                    "roll_number": row.roll_number or "",
                    "department_id": row.department_id,
                    "department": row.department_name,
                    "section_id": row.section_id,
                    "section": row.section_name,
                    "year": row.year,
                    "status": row.auth_status or "pending",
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

        logger.info("Created student %s (%s)", user_id, roll)
        return {
            "id": user_id, "roll_number": roll, "name": data["name"],
            "email": email, "temporary_password": temp_password,
        }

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
                ]:
                    if field in data:
                        setattr(sp, field, data[field])

            await session.commit()

        await invalidate_hydration_cache("student", student_id)
        await NotificationService.send_silent_sync_ping(student_id)
        logger.info("Updated student %s: %s", student_id, data)

    @staticmethod
    async def allot_section(student_ids: list[str], section_id: str) -> int:
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import select, update

            from app.core.tenancy.repository import scope_select
            from app.models.admission import Admission
            from app.models.student_profile import StudentProfile

            stmt = update(StudentProfile).where(
                StudentProfile.user_id.in_(student_ids)
            ).values(section_id=section_id)
            result = await session.execute(stmt)
            # Keep the admission mirror in step with the student profile.
            await session.execute(
                update(Admission).where(
                    Admission.student_id.in_(student_ids),
                    Admission.state == "student",
                ).values(section_id=section_id)
            )
            await session.commit()
            return result.rowcount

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
