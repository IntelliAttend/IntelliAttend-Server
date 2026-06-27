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
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def check_capacity(section_id: str, classroom_id: str) -> dict[str, Any]:
        """
        Utility to verify if a Section fits within a Classroom.
        Returns { "is_safe": bool, "section_size": int, "room_capacity": int }
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_faculty_cohorts(faculty_id: str) -> list[dict[str, Any]]:
        """
        Lists all Section/Subject pairs assigned to a Faculty.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def request_substitution(
        self, slot_id: str, date_str: str, substitute_id: str, reason: str = "Faculty Absent"
    ) -> dict[str, Any] | None:
        """
        Creates a date-specific override for a timetable slot.
        Now generates a deterministic alphanumeric ignition code (v4.1).
        """
        from app.utils.handshake_engine import HandshakeEngine

        from app.core.database import get_session_factory
        from sqlalchemy import select
        from app.models.enrollment import TimetableSlot

        # 1. Fetch the Slot Context from PG
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(TimetableSlot).where(TimetableSlot.id == int(slot_id))
            result = await session.execute(stmt)
            slot_data = result.scalar_one_or_none()
            if not slot_data:
                logger.error("Substitution Failed: Slot %s not found.", slot_id)
                return None

        room_id = slot_data.room_id or ""

        # 2. Handshake code using slot data
        handshake_code = HandshakeEngine.generate_ignition_code(slot_id, date_str, slot_id)

        # 3. Create Override Record (logged only — PG migration pending for timetable_overrides)
        override_id = f"{slot_id}_{date_str}".replace("-", "_")
        logger.info(
            "Substitution created: id=%s slot=%s substitute=%s handshake=%s",
            override_id, slot_id, substitute_id, handshake_code,
        )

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
