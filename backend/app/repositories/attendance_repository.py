"""
Attendance Repository - Handles all attendance-related database operations
"""

import logging
from datetime import UTC
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.tenancy.repository import scope_select
from app.models.attendance_session import AttendanceRecord
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class AttendanceRepository(BaseRepository[AttendanceRecord]):
    """Repository for attendance data access"""

    model_class = AttendanceRecord

    async def get_student_attendance_for_session(
        self, student_id: str, session_id: str
    ) -> AttendanceRecord | None:
        """
        Check if student already marked attendance for session

        Args:
            student_id: Student identifier
            session_id: Session identifier

        Returns:
            Attendance record or None
        """
        return await self.find_one(student_id=student_id, session_id=session_id)

    async def get_session_attendance_list(self, session_id: str) -> list[AttendanceRecord]:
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
    ) -> list[AttendanceRecord]:
        """
        Get attendance history for a student

        Args:
            student_id: Student identifier
            limit: Maximum number of records to return

        Returns:
            List of attendance records
        """
        return await self.find_many(
            filters={"student_id": student_id}, limit=limit, order_by="marked_at", descending=True
        )

    async def ensure_sequence_ahead(self) -> bool:
        """Ensure the attendance_records id sequence is ahead of MAX(id).

        PostgreSQL sequences do NOT rewind when rows are deleted or when rows
        are inserted with explicit ids (e.g. seed/import scripts). If the
        sequence lags behind MAX(id), every new insert collides on the primary
        key and fails with a unique-violation on ``id`` — which the old code
        silently swallowed, causing attendance records to be lost while the
        board still saw an HTTP 200.

        This guard re-syncs the sequence to MAX(id) before bulk marks so a
        desync can never cause silent data loss again. Returns True if a fix
        was applied (sequence was behind), False if already in sync.
        """
        from sqlalchemy import text

        async with self.session_factory() as session:
            result = await session.execute(
                text(
                    "SELECT (SELECT last_value FROM attendance_records_id_seq) AS seq_last, "
                    "       (SELECT COALESCE(max(id), 1) FROM attendance_records) AS tbl_max"
                    # audit-exempt: sequence maintenance - returns two numbers
                    # (the sequence's last value and the table's maximum id),
                    # never a row of tenant data.
                )
            )
            row = result.mappings().one()
            seq_last = int(row["seq_last"])
            tbl_max = int(row["tbl_max"])

            if seq_last >= tbl_max:
                return False

            await session.execute(
                text(
                    "SELECT setval('attendance_records_id_seq', :v, true)"
                    # audit-exempt: sequence maintenance - sets a sequence, reads no rows.
                ),
                {"v": tbl_max},
            )
            await session.commit()
            logger.warning(
                "attendance_records_id_seq desync repaired: last_value=%d -> %d (table max). "
                "This prevents PK collisions on attendance inserts.",
                seq_last,
                tbl_max,
            )
            return True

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
            now = datetime.now(UTC)

            stmt = (
                pg_insert(AttendanceRecord)
                .values(
                    session_id=session_id,
                    student_id=student_id,
                    status=status,
                    confidence_score=confidence_score,
                    device_id=device_id,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    scanned_at=now,
                    created_at=now,
                )
                .on_conflict_do_update(
                    index_elements=["session_id", "student_id"],
                    set_={
                        "status": status,
                        "confidence_score": confidence_score,
                        "device_id": device_id,
                        "ip_address": ip_address,
                        "user_agent": user_agent,
                        "scanned_at": now,
                    },
                )
            )  # Upsert: update status if (session_id, student_id) already exists

            await session.execute(stmt)
            await session.commit()

            # Fetch the record to return the ID
            existing = await session.execute(
                scope_select(select(AttendanceRecord), AttendanceRecord).where(
                    (AttendanceRecord.session_id == session_id)
                    & (AttendanceRecord.student_id == student_id)
                )
            )
            record = existing.scalar_one_or_none()
            return cast(int, record.id) if record else None
