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
        # 1. Fetch the Slot Context — try new schema first
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService
        from app.utils.handshake_engine import HandshakeEngine

        assignment = await TimetableAssignmentService.get_by_id(slot_id)
        slot_data = None

        if assignment:
            slot_data = assignment
        else:
            from app.core.config import settings
            if not settings.LEGACY_FALLBACK_ENABLED:
                slot_data = None
            else:
                slot_doc = await db.collection("timetable_slots").document(slot_id).get()
                if slot_doc.exists:
                    slot_data = slot_doc.to_dict()

        if not slot_data:
            logger.error("Substitution Failed: Slot %s not found.", slot_id)
            return None

        room_id = slot_data.get("classroom_id")

        # 2. Fetch the Room Secret
        room_doc = await db.collection("rooms").document(room_id).get()
        if not room_doc.exists:
            logger.error("Substitution Failed: Room %s not found.", room_id)
            return None

        room_secret = room_doc.to_dict().get("room_secret")
        if not room_secret:
            logger.error("Substitution Failed: Room %s has no secret key.", room_id)
            return None

        # 3. Generate Mathematical Handshake Code
        handshake_code = HandshakeEngine.generate_ignition_code(room_secret, date_str, slot_id)

        # 4. Create Override Record
        # Include section_id in the override ID to prevent collisions when
        # slot_id is a shared definition ID (e.g. "S1" for Period 1 across sections)
        section_id = slot_data.get("section_id", "")
        override_id = f"{section_id}_{slot_id}_{date_str}".replace("-", "_").replace(" ", "_")
        override_data = {
            "slot_id": slot_id,
            "section_id": section_id,
            "date": date_str,
            "type": "SUBSTITUTION",
            "substitute_id": substitute_id,
            "handshake_code": handshake_code,
            "message": f"Substitute: Prof. {substitute_id.split('@')[0]} taking the session ({reason})",
            "status": "APPROVED",
            "created_at": SERVER_TIMESTAMP,
        }

        await db.collection("timetable_overrides").document(override_id).set(override_data)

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
        slot_id: str, date_str: str, reason: str = "Class Cancelled",
        section_id: str | None = None,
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
