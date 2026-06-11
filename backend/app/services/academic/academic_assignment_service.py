"""
Academic Assignment Service - Formalizes the mapping between Faculty, Subjects, and Sections.
Ensures institutional integrity, capacity enforcement, and dynamic substitutions.
"""

import logging
from typing import Any

from google.cloud.firestore import SERVER_TIMESTAMP, FieldFilter

from app.core.firebase import db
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
        # 1. Integrity Check: Ensure entities exist
        faculty_ref = db.collection("users").document(faculty_id)
        subject_ref = db.collection("subjects").document(subject_id)
        section_ref = db.collection("sections").document(section_id)

        # Batch get for performance
        docs = await db.get_all([faculty_ref, subject_ref, section_ref])
        if not all(d.exists for d in docs):
            logger.error(
                "Assignment Failed: One or more entities (Faculty/Subject/Section) do not exist."
            )
            return False

        # 2. Create Assignment Record
        assignment_id = f"{section_id}_{subject_id}_{faculty_id}".lower()
        assignment_data = {
            "faculty_id": faculty_id,
            "subject_id": subject_id,
            "section_id": section_id,
            "is_primary": is_primary,
            "assigned_at": SERVER_TIMESTAMP,
        }

        await db.collection("academic_assignments").document(assignment_id).set(assignment_data)
        logger.info(
            "🛠️ Academic Assignment Created: %s -> %s for Section %s",
            faculty_id,
            subject_id,
            section_id,
        )
        return True

    @staticmethod
    async def check_capacity(section_id: str, classroom_id: str) -> dict[str, Any]:
        """
        Utility to verify if a Section fits within a Classroom.
        Returns { "is_safe": bool, "section_size": int, "room_capacity": int }
        """
        section_ref = db.collection("sections").document(section_id)
        room_ref = db.collection("rooms").document(classroom_id)

        # 1. Fetch data
        section_doc = await section_ref.get()
        room_doc = await room_ref.get()

        if not section_doc.exists or not room_doc.exists:
            return {"is_safe": False, "error": "Section or Room not found"}

        section_data = section_doc.to_dict()
        room_data = room_doc.to_dict()

        # 2. Calculate density
        section_size = section_data.get("students_count")
        if section_size is None:
            # Fallback: Count students in this section
            students_query = db.collection("students").where(
                filter=FieldFilter("section_id", "==", section_id)
            )
            section_size = len([d async for d in students_query.stream()])

        room_capacity = room_data.get("capacity", 60)  # Default to 60 if not set

        return {
            "is_safe": section_size <= room_capacity,
            "section_size": section_size,
            "room_capacity": room_capacity,
            "utilization_rate": (section_size / room_capacity) * 100 if room_capacity > 0 else 0,
        }

    @staticmethod
    async def list_faculty_cohorts(faculty_id: str) -> list[dict[str, Any]]:
        """
        Lists all Section/Subject pairs assigned to a Faculty.
        """
        query = db.collection("academic_assignments").where(
            filter=FieldFilter("faculty_id", "==", faculty_id)
        )
        docs = query.stream()

        cohorts = []
        async for doc in docs:
            data = doc.to_dict()
            cohorts.append(data)
        return cohorts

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
        if not section_id:
            # Try to resolve section_id from timetable_assignments or legacy
            from app.services.academic.timetable_assignment_service import TimetableAssignmentService
            assignment = await TimetableAssignmentService.get_by_id(slot_id)
            if assignment:
                section_id = assignment.get("section_id", "")
            else:
                from app.core.config import settings
                if not settings.LEGACY_FALLBACK_ENABLED:
                    section_id = ""
                else:
                    slot_doc = await db.collection("timetable_slots").document(slot_id).get()
                    if slot_doc.exists:
                        section_id = slot_doc.to_dict().get("section_id", "")

        override_id = f"{section_id}_{slot_id}_{date_str}".replace("-", "_").replace(" ", "_") if section_id else f"{slot_id}_{date_str}".replace("-", "_")
        override_data = {
            "slot_id": slot_id,
            "section_id": section_id or "",
            "date": date_str,
            "type": "CANCELLATION",
            "message": f"IMPORTANT: Class has been CANCELLED ({reason})",
            "status": "APPROVED",
            "created_at": SERVER_TIMESTAMP,
        }

        await db.collection("timetable_overrides").document(override_id).set(override_data)

        # Broadcast to active session
        await AcademicAssignmentService._broadcast_to_smartboard(slot_id, override_data["message"])

        logger.info("📅 Timetable Cancellation: Slot %s on %s (%s)", slot_id, date_str, reason)
        return True

    @staticmethod
    async def _broadcast_to_smartboard(slot_id: str, message: str):
        """
        Internal: Updates an existing active session document so the SmartBoard can react.
        """
        # Find active session referencing this slot
        query = (
            db.collection("sessions")
            .where(filter=FieldFilter("slot_id", "==", slot_id))
            .where(filter=FieldFilter("status", "==", "active"))
            .limit(1)
        )
        docs = [d async for d in query.stream()]

        if docs:
            await docs[0].reference.update(
                {"system_message": message, "administrative_update_at": SERVER_TIMESTAMP}
            )
            logger.info("📡 SmartBoard Broadcast: Update sent to session %s", docs[0].id)
