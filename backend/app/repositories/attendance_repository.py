"""
Attendance Repository - Handles all attendance-related database operations
"""

import logging
from datetime import UTC
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.tenancy.repository import scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession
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
        Returns the new record ID, or ``None`` when the mark was already
        recorded. An offline replay must never overwrite an existing mark's
        status, device or server-stamped ``scanned_at``.

        Args:
            session_id: Attendance session ID
            student_id: Student user ID
            status: Attendance status ("present" | "absent" | "pending_audit")
            confidence_score: Trust engine score (0.0-1.0)
            device_id: Device fingerprint
            ip_address: Request IP
            user_agent: HTTP User-Agent

        Returns:
            Primary key (id) of the new record, or None when the unique
            (session_id, student_id) mark already existed — an idempotent
            success, not an error and not an overwrite.
        """
        from datetime import datetime, timezone

        from app.core.tenancy.context import get_required_tenant

        # attendance_records.institution_id is NOT NULL in the hardened schema.
        # Deriving it from the request's tenant keeps the row scoped and avoids
        # a null-violation that was previously swallowed into failed_count.
        institution_id = get_required_tenant().tenant_id

        async with self.session_factory() as session:
            # ATTENDANCE-004: roster is the authority. Every write path —
            # board tap, offline vault, faculty manual — funnels through this
            # method, so validate here. A student not actively enrolled in
            # the session's section (or a session with no section) is refused.
            from app.models.enrollment import Enrollment

            session_stmt = scope_select(
                select(AttendanceSession.section_id), AttendanceSession
            ).where(AttendanceSession.id == session_id)
            section_id = (await session.execute(session_stmt)).scalar_one_or_none()
            if not section_id:
                raise ValueError("SESSION_SECTION_UNKNOWN")

            roster_stmt = scope_select(select(Enrollment.id), Enrollment).where(
                Enrollment.student_id == student_id,
                Enrollment.section_id == section_id,
                Enrollment.status == "active",
            )
            if (await session.execute(roster_stmt)).first() is None:
                raise ValueError("STUDENT_NOT_IN_ROSTER")

            now = datetime.now(UTC)

            stmt = (
                pg_insert(AttendanceRecord)
                .values(
                    institution_id=institution_id,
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
                # Append-only: a replayed tap hits the unique constraint and
                # is a no-op. The original mark (status, device, scanned_at)
                # is authoritative and must not be rewritten.
                .on_conflict_do_nothing(index_elements=["session_id", "student_id"])
                .returning(AttendanceRecord.id)
            )

            result = await session.execute(stmt)
            # Empty RETURNING means DO NOTHING fired for an existing mark.
            # scalar_one_or_none() is safe on an empty result: idempotent
            # success, never a crash and never an update.
            record_id = result.scalar_one_or_none()
            await session.commit()

            # ATTENDANCE-007: the summary is derived data. Every canonical
            # write (board tap, offline vault, faculty live/correction, v2
            # edit) refreshes it here instead of waiting for end_session.
            try:
                from app.services.attendance.summary_service import AttendanceSummaryService

                await AttendanceSummaryService.recompute_for_session(session_id)
            except Exception as exc:
                logger.warning(
                    "Attendance summary refresh failed for session %s: %s",
                    session_id,
                    str(exc)[:160],
                )
            return cast(int | None, record_id)
