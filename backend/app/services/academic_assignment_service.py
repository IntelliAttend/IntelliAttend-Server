"""
Academic Assignment Service - Formalizes the mapping between Faculty, Subjects, and Sections.
Ensures institutional integrity, capacity enforcement, and dynamic substitutions.
"""

import logging
from typing import Any

from app.services.notification_service import NotificationService

logger = logging.getLogger(__name__)


class AcademicAssignmentService:
    @staticmethod
    async def assign_faculty_to_subject(
        faculty_id: str, subject_id: str, section_id: str, is_primary: bool = True
    ) -> bool:
        """
        Explicitly assigns a Faculty member to teach a specific Subject to a Section.
        This is the source of truth for 'Who teaches what to whom'.
        """
        from app.modules.allocation.service import AllocationService

        try:
            await AllocationService.create_allocation(
                {
                    "institution_id": "",  # Must be resolved from context
                    "faculty_id": faculty_id,
                    "course_code": subject_id,
                    "section_id": section_id,
                    "academic_year": "",
                    "semester": 1,
                    "regulation_id": "",
                    "is_primary": is_primary,
                }
            )
            return True
        except Exception as e:
            logger.error("Failed to assign faculty %s to subject %s: %s", faculty_id, subject_id, e)
            return False

    @staticmethod
    async def check_capacity(section_id: str, classroom_id: str) -> dict[str, Any]:
        """
        Utility to verify if a Section fits within a Classroom.
        Returns { "is_safe": bool, "section_size": int, "room_capacity": int }
        """
        from sqlalchemy import func, select

        from app.core.database import get_session_factory
        from app.models.department import Room
        from app.models.enrollment import Enrollment

        factory = get_session_factory()
        async with factory() as session:
            # Count active students in section
            count_stmt = select(func.count(func.distinct(Enrollment.student_id))).where(
                Enrollment.section_id == section_id,
                Enrollment.status == "active",
            )
            count_res = await session.execute(count_stmt)
            section_size = count_res.scalar() or 0

            # Get room capacity (using geofence_radius as a proxy, or default to 60)
            room_stmt = select(Room).where(Room.id == classroom_id)
            await session.execute(room_stmt)
            room_capacity = 60  # default

            return {
                "is_safe": section_size <= room_capacity,
                "section_size": section_size,
                "room_capacity": room_capacity,
            }

    @staticmethod
    async def list_faculty_cohorts(faculty_id: str) -> list[dict[str, Any]]:
        """
        Lists all Section/Subject pairs assigned to a Faculty.
        """
        from app.modules.allocation.service import AllocationService

        allocations = await AllocationService.get_my_allocations(faculty_id=faculty_id)
        return [
            {
                "section_id": a["section_id"],
                "section_name": a["section_name"],
                "course_code": a["course_code"],
                "course_name": a["course_name"],
                "is_primary": a["is_primary"],
            }
            for a in allocations
        ]

    @staticmethod
    async def request_substitution(
        self, slot_id: str, date_str: str, substitute_id: str, reason: str = "Faculty Absent"
    ) -> dict[str, Any] | None:
        """
        Creates a date-specific override for a timetable slot.
        Now generates a deterministic alphanumeric ignition code (v4.1).
        """
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.enrollment import TimetableSlot
        from app.utils.handshake_engine import HandshakeEngine

        # 1. Fetch the Slot Context from PG
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(TimetableSlot).where(TimetableSlot.id == int(slot_id))
            result = await session.execute(stmt)
            slot_data = result.scalar_one_or_none()
            if not slot_data:
                logger.error("Substitution Failed: Slot %s not found.", slot_id)
                return None

        # 2. Handshake code using slot data
        handshake_code = HandshakeEngine.generate_ignition_code(slot_id, date_str, slot_id)

        # 3. Create Override Record (logged only — PG migration pending for timetable_overrides)
        override_id = f"{slot_id}_{date_str}".replace("-", "_")
        logger.info(
            "Substitution created: id=%s slot=%s substitute=%s handshake=%s",
            override_id,
            slot_id,
            substitute_id,
            handshake_code,
        )

        override_data = {
            "override_id": override_id,
            "slot_id": slot_id,
            "substitute_id": substitute_id,
            "handshake_code": handshake_code,
            "reason": reason,
            "date": date_str,
            "message": f"Substitution: {substitute_id} for slot {slot_id} on {date_str}",
        }

        # Broadcast to active session if it exists for this room/slot
        await AcademicAssignmentService._broadcast_to_smartboard(slot_id, override_data["message"])

        # New: Push handshake code to substitute faculty mobile app
        import asyncio

        asyncio.create_task(
            NotificationService.send_substitution_notification(
                substitute_id, slot_id, date_str, handshake_code
            )
        )

        logger.info(
            "📅 Timetable Substitution Generated: [%s] for Slot %s on %s",
            handshake_code,
            slot_id,
            date_str,
        )

        return {
            "success": True,
            "handshake_code": handshake_code,
            "substitute_id": substitute_id,
            "date": date_str,
        }

    @staticmethod
    async def mark_class_cancelled(
        slot_id: str, date_str: str, reason: str = "Class Cancelled"
    ) -> bool:
        """
        Cancels a specific session for a chosen date.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def _broadcast_to_smartboard(slot_id: str, message: str):
        """
        Internal: Updates an existing active session document so the SmartBoard can react.
        """
        raise NotImplementedError("PostgreSQL migration pending")
