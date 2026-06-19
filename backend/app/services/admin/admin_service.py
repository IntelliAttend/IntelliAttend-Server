"""
Admin Service - Centralized Management Operations
Handles Institutions (Campuses), Departments, and User Onboarding
"""

import logging
from datetime import datetime
from typing import Any


from app.utils.sanitize import sanitize_text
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

        from app.services.academic.faculty_service import FacultyService

        # 0. Integrity Check
        dept_ref = db.collection("departments").document(data.department_id)
        if not (await dept_ref.get()).exists:
            raise ValueError(f"Department {data.department_id} does not exist.")

        user_data = {
            "email": data.email,
            "name": sanitize_text(data.name),
            "role": "faculty",
            "department_id": data.department_id,
            "designation": data.designation,
            "created_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP,
        }
        await db.collection("users").document(data.email).set(user_data)

        # Phase 4.1: Pre-compute timetable view (Background task)
        asyncio.create_task(FacultyService.rebuild_timetable_view(data.email, persist=True))

        logger.info(f"Faculty onboarded and view rebuild triggered: {data.email}")
        return data.email

    @staticmethod
    async def create_timetable_slot(data: dict) -> str:
        """
        Professional Timetable Slot Creation:
        - Checks room availability (double-booking).
        - Checks faculty availability.
        - Enforces Room Capacity vs Section Size.
        """
        raise NotImplementedError("PostgreSQL migration pending")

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
    async def full_account_recovery(identifier: str, actor_id: str, reason: str) -> tuple[bool, str]:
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

        return await SecurityAlertService.list_events(limit, unresolved_only)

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
        from app.core.database import get_session_factory
        from app.models.enrollment import TimetableSlot
        from app.models.department import Course, Section
        from app.models.user import User
        from sqlalchemy import select

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    TimetableSlot,
                    Course.name.label("course_name"),
                    Section.name.label("section_name"),
                    Section.academic_year,
                    Section.semester,
                    User.name.label("faculty_name"),
                )
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .join(User, TimetableSlot.faculty_id == User.id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = result.all()

            day_map = {1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday", 7: "Sunday"}

            return [
                {
                    "slot_id": str(slot.id),
                    "course_code": slot.course_code,
                    "course_name": row.course_name,
                    "subject_name": row.course_name,
                    "subject_code": slot.course_code,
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
        device_id: str, status: str, admin_id: str, reason: str = None
    ) -> bool:
        """
        Update the operational status of a SmartBoard (Approve, Flag, or Maintenance).
        """
        raise NotImplementedError("PostgreSQL migration pending")
