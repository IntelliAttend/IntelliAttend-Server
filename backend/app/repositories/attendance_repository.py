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
        Create new attendance record via the Micro-Batch Queue (v5.3).

        ARCHITECTURE CHANGE: Instead of writing directly to Firestore (which
        drains the gRPC connection pool under load), we enqueue the record into
        a Redis list. The singleton BatchWriter loop flushes all pending records
        as one db.batch().commit() every 500ms.

        MATH: 500 students scanning = 1 Firestore network call (not 500).

        IDEMPOTENCY: doc_id = student_id_session_id ensures no duplicate records
        even if the same student enqueues twice (Firestore set + merge=True is safe).
        """
        import random

        student_id = attendance_data.get("student_id")
        session_id = attendance_data.get("session_id")

        # Unique document ID — the idempotency key
        doc_id = f"{student_id}_{session_id}"
        shard_id = str(random.randint(0, 49))

        # ── Fast Path: enqueue into Redis batch queue (<1ms) ──────────────
        from app.services.batch_writer import BatchWriter

        await BatchWriter.enqueue_attendance(
            doc_id=doc_id,
            collection=self.collection_name,
            data=attendance_data,
            session_id=session_id,
            shard_id=shard_id,
        )

        # Return the doc_id immediately — the write will complete within 500ms
        return doc_id
