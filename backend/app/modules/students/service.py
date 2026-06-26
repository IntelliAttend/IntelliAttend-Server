import logging

from sqlalchemy import func, select

from app.core.database import get_session_factory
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
                    StudentProfile.roll_number,
                    StudentProfile.section_id,
                    StudentProfile.department_id,
                    StudentProfile.year,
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
                }
                for row in rows
            ]

    @staticmethod
    async def get_student(student_id: str) -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    User.id.label("student_id"), User.name, User.email,
                    User.auth_status, User.is_active,
                    StudentProfile.roll_number, StudentProfile.section_id,
                    StudentProfile.department_id, StudentProfile.year,
                    StudentProfile.enrollment_year,
                    Department.name.label("department_name"),
                    Section.name.label("section_name"),
                )
                .join(StudentProfile, User.id == StudentProfile.user_id, isouter=True)
                .join(Department, StudentProfile.department_id == Department.id, isouter=True)
                .join(Section, StudentProfile.section_id == Section.id, isouter=True)
                .where(User.id == student_id, User.role == "student")
            )
            row = (await session.execute(stmt)).one_or_none()
            if not row:
                return None

            enroll_stmt = (
                select(
                    Enrollment.course_code, Enrollment.section_id,
                    Enrollment.academic_year, Enrollment.semester,
                    Enrollment.status,
                )
                .where(Enrollment.student_id == student_id, Enrollment.status == "active")
            )
            enrollments = (await session.execute(enroll_stmt)).all()

            avg_stmt = (
                select(func.avg(AttendanceSummary.attendance_percentage))
                .where(AttendanceSummary.student_id == student_id)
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
    async def update_student(student_id: str, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            user = await session.get(User, student_id)
            if not user or user.role != "student":
                raise ValueError("STUDENT_NOT_FOUND")

            if "name" in data:
                user.name = data["name"]

            sp_stmt = select(StudentProfile).where(StudentProfile.user_id == student_id)
            sp = (await session.execute(sp_stmt)).scalar_one_or_none()

            if sp:
                if "section_id" in data:
                    sp.section_id = data["section_id"]
                if "department_id" in data:
                    sp.department_id = data["department_id"]
                if "year" in data:
                    sp.year = int(data["year"])
            await session.commit()

        await invalidate_hydration_cache("student", student_id)
        await NotificationService.send_silent_sync_ping(student_id)
        logger.info("Updated student %s: %s", student_id, data)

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

            new_status = "inactive" if user.is_active else "active"
            user.is_active = not user.is_active
            await session.commit()

            new_label = "blocked" if not user.is_active else "unblocked"
            logger.info("Account %s for %s by admin %s", new_label, user_id, admin_uid)
            return new_label
