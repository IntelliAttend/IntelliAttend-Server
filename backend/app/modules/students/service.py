import logging
from datetime import UTC

from sqlalchemy import func, select

from app.core.database import bind_session_tenant, get_session_factory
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
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    User.id.label("student_id"),
                    User.name,
                    User.email,
                    User.auth_status,
                    User.phone,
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
                )
                .join(StudentProfile, User.id == StudentProfile.user_id, isouter=True)
                .join(Department, StudentProfile.department_id == Department.id, isouter=True)
                .join(Section, StudentProfile.section_id == Section.id, isouter=True)
                .where(User.role == "student", User.is_active == True)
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
                select(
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
                )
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

            enroll_stmt = select(
                Enrollment.course_code,
                Enrollment.section_id,
                Enrollment.academic_year,
                Enrollment.semester,
                Enrollment.status,
            ).where(Enrollment.student_id == student_id, Enrollment.status == "active")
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
    async def create_student(data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            roll = data["roll_number"].upper()
            user_id = f"{roll.lower()}@mrcet.ac.in"

            # Check if user exists
            existing_user = await session.get(User, user_id)
            if existing_user:
                raise ValueError("STUDENT_EXISTS")

            user = User(
                id=user_id,
                institution_id="mrcet",
                email=data["email"],
                role="student",
                name=data["name"],
                phone=data.get("phone"),
                auth_status="pending",
                first_login_completed=False,
                is_test_account=False,
                is_active=True,
            )
            session.add(user)

            from app.core.tenancy.repository import stamp_if_context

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
            logger.info("Created student %s (%s)", user_id, roll)

            # Admission → identity card. This session came from the factory
            # directly (no request TenantContext), so bind it to the student's
            # tenant before any RLS-protected card write. The student is already
            # committed: a provisioning failure must never roll back admission.
            await bind_session_tenant(session, user.institution_id)
            await StudentService._issue_card_after_admission(session, user)

            return {"id": user_id, "roll_number": roll, "name": user.name}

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
        factory = get_session_factory()
        async with factory() as session:
            user = await session.get(User, student_id)
            if not user or user.role != "student":
                raise ValueError("STUDENT_NOT_FOUND")

            if "name" in data:
                user.name = data["name"]
            if "phone" in data:
                user.phone = data["phone"]

            sp_stmt = select(StudentProfile).where(StudentProfile.user_id == student_id)
            sp = (await session.execute(sp_stmt)).scalar_one_or_none()

            if sp:
                # Update base profile
                if "section_id" in data:
                    sp.section_id = data["section_id"]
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
    async def delete_student(student_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            user = await session.get(User, student_id)
            if not user or user.role != "student":
                raise ValueError("STUDENT_NOT_FOUND")

            # Soft delete by marking inactive and recording deleted_at
            user.is_active = False
            sp_stmt = select(StudentProfile).where(StudentProfile.user_id == student_id)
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

            stmt = select(Device).where(Device.user_id == student_id, Device.status == "active")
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
            user = await session.get(User, user_id)
            if not user:
                raise ValueError("USER_NOT_FOUND")

            user.is_active = not user.is_active
            await session.commit()

            new_label = "blocked" if not user.is_active else "unblocked"
            logger.info("Account %s for %s by admin %s", new_label, user_id, admin_uid)
            return new_label
