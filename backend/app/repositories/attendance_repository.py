"""
Attendance Repository - Handles all attendance-related database operations
"""

import logging
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.attendance_session import AttendanceAudit, AttendanceRecord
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

    async def create_attendance_record_pg(
        self,
        session_id: str,
        student_id: str,
        status: str = "present",
        confidence_score: float = 1.0,
        device_id: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> int:
        """
        Create attendance record in PostgreSQL (Primary DB).

        MIGRATION PATH: Replaces Firestore student_attendance writes in StudentScanService.
        Returns the auto-generated record ID for use in audit logs.

        Args:
            session_id: Attendance session ID
            student_id: Student user ID
            status: Attendance status ("present" | "absent" | "pending_audit")
            confidence_score: Trust engine score (0.0-1.0)
            device_id: Device fingerprint
            ip_address: Request IP
            user_agent: HTTP User-Agent

        Returns:
            Primary key (id) of created AttendanceRecord
        """
        from datetime import datetime, timezone

        async with self.session_factory() as session:
            now = datetime.now(timezone.utc).replace(tzinfo=None)

            stmt = pg_insert(AttendanceRecord).values(
                session_id=session_id,
                student_id=student_id,
                status=status,
                confidence_score=confidence_score,
                device_id=device_id,
                ip_address=ip_address,
                user_agent=user_agent,
                scanned_at=now,
                created_at=now,
            ).on_conflict_do_nothing()  # Idempotency: if (session_id, student_id) already exists, skip

            result = await session.execute(stmt)
            await session.commit()

            # Fetch the record to return the ID
            existing = await session.execute(
                select(AttendanceRecord).where(
                    (AttendanceRecord.session_id == session_id)
                    & (AttendanceRecord.student_id == student_id)
                )
            )
            record = existing.scalar_one_or_none()
            return record.id if record else None

    async def create_attendance_audit_pg(
        self,
        attendance_record_id: int,
        event_type: str,
        evidence_data: dict[str, Any],
    ) -> int:
        """
        Create audit log entry for a scan in PostgreSQL (Primary DB).

        Stores the full trust engine evidence and decision context for compliance
        and debugging.

        Args:
            attendance_record_id: FK to AttendanceRecord
            event_type: "scan" | "manual_mark" | "admin_override"
            evidence_data: Full trust engine output (GPS, device, flags, etc.)

        Returns:
            Primary key (id) of created AttendanceAudit
        """
        from datetime import datetime, timezone

        async with self.session_factory() as session:
            now = datetime.now(timezone.utc).replace(tzinfo=None)

            audit = AttendanceAudit(
                attendance_record_id=attendance_record_id,
                event_type=event_type,
                trust_score=evidence_data.get("trust_score", 0),
                gps_latitude=evidence_data.get("gps_latitude"),
                gps_longitude=evidence_data.get("gps_longitude"),
                gps_accuracy=evidence_data.get("gps_accuracy_meters"),
                device_fingerprint=evidence_data.get("device_fingerprint"),
                integrity_payload=evidence_data.get("integrity_payload", {}),
                is_offline=evidence_data.get("was_offline", False),
                details=None,  # Full evidence stored in integrity_payload JSON
                created_at=now,
            )

            session.add(audit)
            await session.commit()
            return audit.id
