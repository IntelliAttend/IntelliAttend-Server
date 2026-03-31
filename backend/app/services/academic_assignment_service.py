"""
Academic Assignment Service - Formalizes the mapping between Faculty, Subjects, and Sections.
Ensures institutional integrity, capacity enforcement, and dynamic substitutions.
"""

import logging
from typing import Any
from google.cloud.firestore import FieldFilter, SERVER_TIMESTAMP
from app.core.firebase import db

logger = logging.getLogger(__name__)

class AcademicAssignmentService:
    @staticmethod
    async def assign_faculty_to_subject(
        faculty_id: str, 
        subject_id: str, 
        section_id: str, 
        is_primary: bool = True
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
            logger.error("Assignment Failed: One or more entities (Faculty/Subject/Section) do not exist.")
            return False

        # 2. Create Assignment Record
        assignment_id = f"{section_id}_{subject_id}_{faculty_id}".lower()
        assignment_data = {
            "faculty_id": faculty_id,
            "subject_id": subject_id,
            "section_id": section_id,
            "is_primary": is_primary,
            "assigned_at": SERVER_TIMESTAMP
        }

        await db.collection("academic_assignments").document(assignment_id).set(assignment_data)
        logger.info("🛠️ Academic Assignment Created: %s -> %s for Section %s", faculty_id, subject_id, section_id)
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
            students_query = db.collection("students").where(filter=FieldFilter("section_id", "==", section_id))
            section_size = len([d async for d in students_query.stream()])

        room_capacity = room_data.get("capacity", 60) # Default to 60 if not set

        return {
            "is_safe": section_size <= room_capacity,
            "section_size": section_size,
            "room_capacity": room_capacity,
            "utilization_rate": (section_size / room_capacity) * 100 if room_capacity > 0 else 0
        }

    @staticmethod
    async def list_faculty_cohorts(faculty_id: str) -> list[dict[str, Any]]:
        """
        Lists all Section/Subject pairs assigned to a Faculty.
        """
        query = db.collection("academic_assignments").where(filter=FieldFilter("faculty_id", "==", faculty_id))
        docs = query.stream()
        
        cohorts = []
        async for doc in docs:
            data = doc.to_dict()
            cohorts.append(data)
        return cohorts

    @staticmethod
    async def request_substitution(
        slot_id: str, 
        date_str: str, 
        substitute_id: str, 
        reason: str = "Faculty Absent"
    ) -> bool:
        """
        Creates a date-specific override for a timetable slot.
        Replaces the original faculty with a substitute.
        """
        override_id = f"{slot_id}_{date_str}".replace("-", "_")
        override_data = {
            "slot_id": slot_id,
            "date": date_str,
            "type": "SUBSTITUTION",
            "substitute_id": substitute_id,
            "message": f"Substitute: Prof. {substitute_id.split('@')[0]} taking the session ({reason})",
            "status": "APPROVED",
            "created_at": SERVER_TIMESTAMP
        }

        await db.collection("timetable_overrides").document(override_id).set(override_data)
        
        # Broadcast to active session if it exists for this room/slot
        await AcademicAssignmentService._broadcast_to_smartboard(slot_id, override_data["message"])
        
        logger.info("📅 Timetable Substitution: Slot %s on %s -> %s", slot_id, date_str, substitute_id)
        return True

    @staticmethod
    async def mark_class_cancelled(
        slot_id: str, 
        date_str: str, 
        reason: str = "Class Cancelled"
    ) -> bool:
        """
        Cancels a specific session for a chosen date.
        """
        override_id = f"{slot_id}_{date_str}".replace("-", "_")
        override_data = {
            "slot_id": slot_id,
            "date": date_str,
            "type": "CANCELLATION",
            "message": f"IMPORTANT: Class has been CANCELLED ({reason})",
            "status": "APPROVED",
            "created_at": SERVER_TIMESTAMP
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
        query = db.collection("ActiveSessions").where(filter=FieldFilter("slot_id", "==", slot_id)).where(filter=FieldFilter("status", "==", "active")).limit(1)
        docs = [d async for d in query.stream()]
        
        if docs:
            await docs[0].reference.update({
                "system_message": message,
                "administrative_update_at": SERVER_TIMESTAMP
            })
            logger.info("📡 SmartBoard Broadcast: Update sent to session %s", docs[0].id)
