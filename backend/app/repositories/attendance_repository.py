"""
Attendance Repository - Handles all attendance-related database operations
"""

import logging
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class AttendanceRepository(BaseRepository):
    """Repository for attendance data access"""

    collection_name = "student_attendance"

    async def get_student_attendance_for_session(
        self, student_id: str, session_id: str
    ) -> dict[str, Any] | None:
        """
        Check if student already marked attendance for session

        Args:
            student_id: Student identifier
            session_id: Session identifier

        Returns:
            Attendance record or None
        """
        return await self.find_one({"student_id": student_id, "session_id": session_id})

    async def get_session_attendance_list(self, session_id: str) -> list[dict[str, Any]]:
        """
        Get all attendance records for a session

        Args:
            session_id: Session identifier

        Returns:
            List of attendance records
        """
        return await self.find_many(
            filters={"session_id": session_id}, order_by="marked_at", descending=False
        )

    async def get_student_attendance_history(
        self, student_id: str, limit: int | None = 100
    ) -> list[dict[str, Any]]:
        """
        Get attendance history for a student

        Args:
            student_id: Student identifier
            limit: Maximum records to return

        Returns:
            List of attendance records
        """
        return await self.find_many(
            filters={"student_id": student_id}, limit=limit, order_by="marked_at", descending=True
        )

    async def create_attendance_record(self, attendance_data: dict[str, Any]) -> str:
        """
        Create new attendance record using a transaction and increment session count.

        Args:
            attendance_data: Attendance record data

        Returns:
            Created record ID
        """
        from google.cloud import firestore
        from google.cloud.firestore import Increment

        from app.core.firebase import SERVER_TIMESTAMP

        attendance_ref = self.db.collection(self.collection_name).document()
        session_id = attendance_data.get("session_id")

        @firestore.async_transactional
        async def create_in_transaction(transaction, att_ref, sess_id, data):
            # 1. Add attendance record
            data["marked_at"] = SERVER_TIMESTAMP
            transaction.set(att_ref, data)

            # 2. Increment present_count in session if exists
            if sess_id:
                session_ref = self.db.collection("sessions").document(sess_id)
                transaction.update(session_ref, {"total_students_present": Increment(1)})

            return att_ref.id

        return await create_in_transaction(
            self.db.transaction(), attendance_ref, session_id, attendance_data
        )

