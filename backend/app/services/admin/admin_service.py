"""
Admin Service - Centralized Management Operations
Handles Institutions (Campuses), Departments, and User Onboarding
"""

import logging
from datetime import UTC, datetime
from typing import Any

from app.core.tenancy.repository import scope_select
from app.schemas.admin_schema import (
    BlockCreate,
    DepartmentCreate,
    FacultyOnboarding,
    InstitutionOnboarding,
    RoomOnboarding,
    SectionCreate,
    StudentOnboarding,
    SubjectCreate,
)
from app.services.audit_service import AuditService
from app.utils.sanitize import sanitize_text

logger = logging.getLogger(__name__)


class AdminService:
    """Service for administrative onboarding tasks"""

    COLLECTION_DEPTS = "departments"
    COLLECTION_INSTS = "campuses"  # Reusing campuses for Institutions

    @staticmethod
    async def create_department(dept: DepartmentCreate) -> str:
        """Register a new academic department"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_departments(institution_id: str | None = None) -> list[dict[str, Any]]:
        """List all departments, optionally for a specific institution"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def create_block(data: BlockCreate) -> str:
        """Register a physical block within a campus"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def create_section(data: SectionCreate) -> str:
        """Register an academic section"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def create_subject(data: SubjectCreate) -> str:
        """Register a course/subject"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def onboard_institution(data: InstitutionOnboarding) -> str:
        """
        Simplified onboarding of an institution.
        Creates a new Campus record.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def onboard_student(data: StudentOnboarding) -> str:
        """
        Onboard a student: Creates user and student record.
        Verification: Ensures section_id exists.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def onboard_faculty(data: FacultyOnboarding) -> str:
        """
        Onboard a faculty member.
        Verification: Ensures department_id exists.
        """
        import asyncio
        from datetime import timezone

        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.department import Department
        from app.models.faculty_profile import FacultyProfile
        from app.models.user import User
        from app.services.academic.faculty_service import FacultyService

        factory = get_session_factory()

        # 0. Integrity Check
        async with factory() as session:
            dept_stmt = scope_select(select(Department), Department).where(Department.id == data.department_id)
            dept = await session.execute(dept_stmt)
            if not dept.scalar_one_or_none():
                raise ValueError(f"Department {data.department_id} does not exist.")

            now = datetime.now(UTC)
            user = User(
                id=data.email,
                email=data.email,
                name=sanitize_text(data.name),
                role="faculty",
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            from app.core.tenancy.repository import stamp_if_context

            fp = FacultyProfile(
                user_id=data.email,
                department_id=data.department_id,
                designation=data.designation,
            )
            stamp_if_context(fp)
            session.add(fp)
            await session.commit()

        # Phase 4.1: Pre-compute timetable view (Background task)
        asyncio.create_task(FacultyService.rebuild_timetable_view(data.email, persist=True))

        logger.info(f"Faculty onboarded and view rebuild triggered: {data.email}")
        return data.email

    @staticmethod
    async def create_timetable_slot(data: dict) -> str:
        """Create a timetable slot in PostgreSQL."""
        from datetime import time

        from sqlalchemy import or_, select

        from app.core.database import get_session_factory
        from app.core.tenancy.repository import scope_select
        from app.models.enrollment import TimetableSlot

        section_id = data.get("section_id") or data.get("section")
        course_code = data.get("course_code") or data.get("subject_code") or data.get("subjectCode")
        faculty_emails = (
            data.get("faculty_emails") or [data.get("faculty_id")] if data.get("faculty_id") else []
        )
        faculty_id = faculty_emails[0] if faculty_emails else data.get("classTeacher", "")
        room_id = data.get("room_id") or data.get("room_number") or ""
        day_of_week = data.get("day_of_week", 1)
        start_str = data.get("start_time", "09:00")
        end_str = data.get("end_time", "10:00")
        slot_type = data.get("slot_type", "regular")

        # ATTENDANCE-010: never coerce an invalid time/day into a plausible
        # one. A bad cell must be rejected loudly, not silently rescheduled.
        if isinstance(day_of_week, str):
            day_map = {
                "monday": 1,
                "tuesday": 2,
                "wednesday": 3,
                "thursday": 4,
                "friday": 5,
                "saturday": 6,
                "sunday": 7,
            }
            if day_of_week.lower() not in day_map:
                raise ValueError("INVALID_DAY_OF_WEEK")
            day_of_week = day_map[day_of_week.lower()]
        if not isinstance(day_of_week, int) or not 1 <= day_of_week <= 7:
            raise ValueError("INVALID_DAY_OF_WEEK")

        try:
            sh, sm = map(int, str(start_str).split(":"))
            eh, em = map(int, str(end_str).split(":"))
        except (ValueError, TypeError):
            raise ValueError("INVALID_TIME_FORMAT")
        if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
            raise ValueError("INVALID_TIME_FORMAT")
        if (sh, sm) >= (eh, em):
            raise ValueError("END_BEFORE_START")

        factory = get_session_factory()
        async with factory() as session:
            from app.core.tenancy.repository import stamp_if_context

            # ATTENDANCE-010: a fabricated room id would fail the FK with a
            # 500; refuse it with a clear client error instead.
            if room_id:
                from app.models.department import Room

                room_exists = await session.scalar(
                    scope_select(select(Room.id), Room).where(Room.id == room_id)
                )
                if room_exists is None:
                    raise ValueError("ROOM_NOT_FOUND")

            # Overlap: the same section, room or faculty cannot be in two
            # places at once on the same day.
            from app.models.enrollment import TimetableSlot as _ExistingSlot

            overlap_stmt = scope_select(select(_ExistingSlot.id), _ExistingSlot).where(
                _ExistingSlot.day_of_week == day_of_week,
                _ExistingSlot.start_time < time(eh, em),
                _ExistingSlot.end_time > time(sh, sm),
            )
            overlap_stmt = overlap_stmt.where(
                or_(
                    _ExistingSlot.section_id == section_id,
                    _ExistingSlot.room_id == room_id if room_id else False,
                    _ExistingSlot.faculty_id == faculty_id if faculty_id else False,
                )
            )
            if (await session.execute(overlap_stmt.limit(1))).first() is not None:
                raise ValueError("SLOT_OVERLAP")

            slot = TimetableSlot(
                course_code=course_code,
                faculty_id=faculty_id,
                section_id=section_id,
                room_id=room_id,
                slot_type=slot_type,
                day_of_week=int(day_of_week),
                start_time=time(sh, sm),
                end_time=time(eh, em),
                # Link the timetable entry to the slot component it was built
                # from; this is how kind/duration survive a save.
                slot_definition_id=data.get("slot_definition_id"),
            )
            stamp_if_context(slot)
            session.add(slot)
            await session.commit()
            await session.refresh(slot)
            return str(slot.id)

    @staticmethod
    async def update_timetable_slot(slot_id: str, data: dict) -> None:
        """Update a timetable slot in PostgreSQL."""
        from datetime import time

        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.enrollment import TimetableSlot

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(TimetableSlot.id == int(slot_id))
            result = await session.execute(stmt)
            slot = result.scalar_one_or_none()
            if not slot:
                raise ValueError("SLOT_NOT_FOUND")

            if "course_code" in data:
                slot.course_code = data["course_code"]
            if "section_id" in data or "section" in data:
                slot.section_id = data.get("section_id") or data["section"]
            faculty_emails = data.get("faculty_emails") or data.get("faculty_id", "")
            if isinstance(faculty_emails, list) and faculty_emails:
                slot.faculty_id = faculty_emails[0]
            elif isinstance(faculty_emails, str) and faculty_emails:
                slot.faculty_id = faculty_emails
            if "room_id" in data or "room_number" in data:
                slot.room_id = data.get("room_id") or data["room_number"]
            if "day_of_week" in data:
                slot.day_of_week = int(data["day_of_week"])
            if "start_time" in data:
                try:
                    sh, sm = map(int, data["start_time"].split(":"))
                    slot.start_time = time(sh, sm)
                except (ValueError, TypeError):
                    pass
            if "end_time" in data:
                try:
                    eh, em = map(int, data["end_time"].split(":"))
                    slot.end_time = time(eh, em)
                except (ValueError, TypeError):
                    pass
            if "slot_type" in data:
                slot.slot_type = data["slot_type"]
            if "slot_definition_id" in data:
                slot.slot_definition_id = data["slot_definition_id"]

            await session.commit()

    @staticmethod
    async def delete_timetable_slot(slot_id: str) -> None:
        """Delete a timetable slot from PostgreSQL."""
        from sqlalchemy import func, select

        from app.core.database import get_session_factory
        from app.models.enrollment import Enrollment, TimetableSlot

        factory = get_session_factory()
        async with factory() as session:
            # ON DELETE CASCADE on enrollments.timetable_slot_id would wipe
            # historical enrollment rows. Block deletion whenever ANY
            # enrollment references this slot, not just active ones.
            refs = await session.scalar(
                select(func.count())
                .select_from(Enrollment)
                .where(Enrollment.timetable_slot_id == int(slot_id))
            )
            if refs:
                raise ValueError("SLOT_HAS_ENROLLMENTS")

            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(TimetableSlot.id == int(slot_id))
            result = await session.execute(stmt)
            slot = result.scalar_one_or_none()
            if not slot:
                raise ValueError("SLOT_NOT_FOUND")
            await session.delete(slot)
            await session.commit()

    @staticmethod
    async def create_slot_template(tenant_id: str, data: dict) -> str:
        """
        Create a reusable slot template (e.g. P1, Lab Block).
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_slot_templates(tenant_id: str) -> list[dict]:
        """
        List all reusable slot templates for a tenant.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def register_room_complete(data: RoomOnboarding) -> str:
        """Register a room with basic details"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def force_clear_device(identifier: str, actor_id: str, reason: str) -> bool:
        """
        HARD RECOVERY: Senior Admin action to completely wipe a user's device binding.
        Used when a device is lost, stolen, or compromised.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def full_account_recovery(
        identifier: str, actor_id: str, reason: str
    ) -> tuple[bool, str]:
        """
        COMPLETE ACCOUNT RECOVERY: One-shot reset for total lockout scenarios.

        Performs all of the following atomically:
        1. Generates a cryptographically secure temporary password
        2. Updates Firebase Auth password (if firebase_uid exists) or Firestore hash
        3. Clears device binding (device_id, fingerprint)
        4. Revokes all active sessions/tokens
        5. Sets account to ACTIVE status
        6. Sets permit_swap for immediate device registration
        7. Sends security alert email to the user's registered email
        8. Logs full audit trail

        Returns (success, temp_password).
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_security_events(limit: int = 50, unresolved_only: bool = False) -> list[dict]:
        """
        Institutional Audit: List all security violations for the Admin Dashboard.
        """
        from app.services.security.security_alert_service import SecurityAlertService

        return await SecurityAlertService.list_events(limit, unresolved_only)  # type: ignore[no-any-return]

    @staticmethod
    async def permit_device_swap(identifier: str, actor_id: str) -> bool:
        """
        Administrative Action: Permits a device migration by clearing binding and bypassing cooldown.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_snapshot() -> dict[str, Any]:
        """Fetch a full snapshot of the enterprise hierarchy in parallel"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_students(limit: int = 100) -> list[dict]:
        """List all students (limited)"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_faculty(limit: int = 100) -> list[dict]:
        """List all faculty members (limited)"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_master_timetable() -> list[dict[str, Any]]:
        """Return all timetable slots with course, section, faculty, room info."""
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.department import Course, Section
        from app.models.enrollment import TimetableSlot
        from app.models.user import User

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    TimetableSlot,
                    Course.name.label("course_name"),
                    Course.short_name.label("course_short_name"),
                    Section.name.label("section_name"),
                    Section.academic_year,
                    Section.semester,
                    User.name.label("faculty_name"),
                ), TimetableSlot)
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .join(User, TimetableSlot.faculty_id == User.id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = result.all()

            day_map = {
                1: "Monday",
                2: "Tuesday",
                3: "Wednesday",
                4: "Thursday",
                5: "Friday",
                6: "Saturday",
                7: "Sunday",
            }

            return [
                {
                    "slot_id": str(slot.id),
                    "course_code": slot.course_code,
                    "course_name": row.course_name,
                    "subject_name": row.course_name,
                    "subject_code": slot.course_code,
                    "short_name": row.course_short_name or slot.course_code,
                    "section_id": slot.section_id,
                    "section_name": row.section_name,
                    "academic_year": row.academic_year,
                    "semester": row.semester,
                    "faculty_id": slot.faculty_id,
                    "faculty_name": row.faculty_name,
                    "faculty_emails": [slot.faculty_id],
                    "room_number": "",
                    "room_id": slot.room_id or "",
                    "day_of_week": day_map.get(slot.day_of_week, "Monday"),
                    "start_time": str(slot.start_time) if slot.start_time else "",
                    "end_time": str(slot.end_time) if slot.end_time else "",
                    "slot_type": slot.slot_type,
                }
                for slot, row in rows
            ]

    @staticmethod
    async def list_smartboards(institution_id: str) -> list[dict]:
        """
        List all hardware assigned to a specific college/campus.
        Interfaces with SmartBoardService for hardware-level data.
        """
        from app.services.board.smartboard_service import SmartBoardService

        return await SmartBoardService.list_institutional_hardware(institution_id)

    @staticmethod
    async def update_smartboard_status(
        device_id: str, status: str, admin_id: str, reason: str | None = None
    ) -> bool:
        """
        Update the operational status of a SmartBoard (Approve, Flag, or Maintenance).
        """
        raise NotImplementedError("PostgreSQL migration pending")
