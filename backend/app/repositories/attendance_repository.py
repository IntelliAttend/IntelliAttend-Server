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
        Create new attendance record using a transaction with a unique document ID
        (student_id + session_id) to enforce strict idempotency.
        
        This prevents duplicate attendance records and double-counting in high-concurrency
        scenarios like the "Desperate Student" test case.
        """
        import random
        from google.cloud import firestore
        from google.cloud.firestore import Increment
        from app.core.firebase import SERVER_TIMESTAMP

        student_id = attendance_data.get("student_id")
        session_id = attendance_data.get("session_id")
        
        # Unique document ID for strict idempotency
        doc_id = f"{student_id}_{session_id}"
        attendance_ref = self.db.collection(self.collection_name).document(doc_id)
        
        # Determine which shard to increment (0-49)
        NUM_SHARDS = 50
        shard_id = str(random.randint(0, NUM_SHARDS - 1))

        @firestore.async_transactional
        async def create_in_transaction(transaction, att_ref, sess_id, data, s_id):
            # 1. Check for existence (Strict Idempotency)
            snapshot = await att_ref.get(transaction=transaction)
            if snapshot.exists:
                # Instead of error here, we return the existing ID to signify "already done"
                # The service layer checks for duplicates beforehand, but this is the safety net.
                return snapshot.id, True

            # 2. Add attendance record
            data["marked_at"] = SERVER_TIMESTAMP
            transaction.set(att_ref, data)

            # 3. Increment sharded present_count
            if sess_id:
                shard_ref = self.db.collection("sessions").document(sess_id).collection("shards").document(s_id)
                transaction.set(shard_ref, {"count": Increment(1)}, merge=True)

            return att_ref.id, False

        record_id, already_exists = await create_in_transaction(
            self.db.transaction(), attendance_ref, session_id, attendance_data, shard_id
        )
        
        if already_exists:
            # Re-raise as 409 if the race condition happened
            from fastapi import HTTPException
            raise HTTPException(
                status_code=409,
                detail={"error_code": "DUPLICATE_ATTENDANCE", "message": "Attendance already marked"}
            )
            
        return record_id
