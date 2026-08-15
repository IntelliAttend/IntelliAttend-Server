"""
AttendanceService — Attendance records, batch submission, summary recomputation, corrections.

Converges on AttendanceRecord (PostgreSQL) — the single canonical table
for all attendance sources (SmartBoard tap, faculty manual, batch submit).
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


@dataclass
class BatchResult:
    """Result of batch attendance submission."""

    session_id: str
    present: int
    absent: int
    total: int
    finalized: bool


class AttendanceEngine:
    """Manages attendance records in PostgreSQL."""

    async def mark_student(
        self,
        session_id: str,
        student_id: str,
        board_id: str,
        status_val: str = "present",
    ) -> dict[str, Any]:
        """Mark a single student's attendance. Broadcasts student_verified."""
        from app.repositories.attendance_repository import AttendanceRepository
        from app.repositories.session_repository import SessionRepository
        from app.services.system.broadcast_helper import build_student_verified_payload
        from app.services.system.websocket_manager import manager

        # Validate session
        session = await SessionRepository().find_one(id=session_id)
        if not session:
            raise ValueError("SESSION_NOT_FOUND")
        if session.status not in ("active", "ACTIVE", "igniting", "IGNITING"):
            raise ValueError("SESSION_INACTIVE")

        repo = AttendanceRepository()
        await repo.create_attendance_record_pg(
            session_id=session_id,
            student_id=student_id,
            status=status_val,
            confidence_score=1.0,
            device_id=f"SMARTBOARD_{board_id}",
        )

        # Resolve student name
        try:
            from app.repositories.user_repository import UserRepository

            user = await UserRepository().get_by_id(student_id)
            resolved_name = user.name if hasattr(user, "name") and user.name else student_id
        except Exception:
            resolved_name = student_id

        # Broadcast
        payload = build_student_verified_payload(
            student_id=student_id,
            student_name=resolved_name,
            source="smartboard_tap",
            status=status_val.upper() if isinstance(status_val, str) else "PRESENT",
        )
        try:
            await manager.broadcast_to_attendance(session_id, payload)
        except Exception as e:
            logger.warning(
                "AttendanceService: broadcast student_verified failed for %s: %s", student_id, e
            )

        return {"student_id": student_id, "status": status_val, "success": True}

    async def batch_submit(
        self,
        session_id: str,
        present_ids: list[str],
        absent_ids: list[str],
        board_id: str,
        finalize: bool = True,
    ) -> BatchResult:
        """Batch submit attendance. If finalize=True, locks the session."""
        from app.repositories.attendance_repository import AttendanceRepository
        from app.repositories.session_repository import SessionRepository

        session = await SessionRepository().find_one(id=session_id)
        if not session:
            raise ValueError("SESSION_NOT_FOUND")
        if session.status not in ("active", "ACTIVE", "igniting", "IGNITING"):
            raise ValueError("SESSION_INACTIVE")

        repo = AttendanceRepository()
        marked_present = 0
        marked_absent = 0

        for student_id in present_ids:
            try:
                await repo.create_attendance_record_pg(
                    session_id=session_id,
                    student_id=student_id,
                    status="present",
                    confidence_score=1.0,
                    device_id=f"SMARTBOARD_{board_id}",
                )
                marked_present += 1
            except Exception as e:
                logger.warning("AttendanceService: mark present failed for %s: %s", student_id, e)

        for student_id in absent_ids:
            try:
                await repo.create_attendance_record_pg(
                    session_id=session_id,
                    student_id=student_id,
                    status="absent",
                    confidence_score=1.0,
                    device_id=f"SMARTBOARD_{board_id}",
                )
                marked_absent += 1
            except Exception as e:
                logger.warning("AttendanceService: mark absent failed for %s: %s", student_id, e)

        if finalize:
            try:
                if session.submitted_at is None:
                    session.submitted_at = datetime.now(UTC).replace(tzinfo=None)
                    await SessionRepository().update(session)
                    logger.info("AttendanceService: session %s finalized", session_id)
            except Exception as e:
                logger.warning("AttendanceService: finalize failed for %s: %s", session_id, e)

        await self._broadcast_marks(
            session_id=session_id,
            present_student_ids=present_ids,
            absent_student_ids=absent_ids,
            marked_present=marked_present,
            marked_absent=marked_absent,
            board_id=board_id,
            finalized=finalize,
        )

        return BatchResult(
            session_id=session_id,
            present=marked_present,
            absent=marked_absent,
            total=marked_present + marked_absent,
            finalized=finalize,
        )

    async def save_draft(
        self,
        session_id: str,
        present_ids: list[str],
        absent_ids: list[str],
        board_id: str,
    ) -> BatchResult:
        """Save attendance without finalizing."""
        return await self.batch_submit(
            session_id=session_id,
            present_ids=present_ids,
            absent_ids=absent_ids,
            board_id=board_id,
            finalize=False,
        )

    async def get_present_count(self, session_id: str) -> int:
        """Count present students from PostgreSQL for a session."""
        from sqlalchemy import func, select

        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceRecord

        factory = get_session_factory()
        async with factory() as db:
            stmt = (
                select(func.count())
                .select_from(AttendanceRecord)
                .where(
                    AttendanceRecord.session_id == session_id,
                    AttendanceRecord.status == "present",
                )
            )
            result = await db.execute(stmt)
            return result.scalar() or 0

    async def _broadcast_marks(
        self,
        session_id: str,
        present_student_ids: list[str],
        absent_student_ids: list[str],
        marked_present: int,
        marked_absent: int,
        board_id: str,
        finalized: bool = True,
    ) -> None:
        """Broadcast attendance events so all connected clients stay in sync."""
        from app.services.system.broadcast_helper import (
            build_count_update_payload,
            build_student_verified_payload,
        )
        from app.services.system.websocket_manager import manager

        # Resolve student names
        resolved_names: dict[str, str] = {}
        try:
            from app.repositories.user_repository import UserRepository

            for sid in present_student_ids:
                try:
                    user = await UserRepository().get_by_id(sid)
                    if user:
                        resolved_names[sid] = user.name if hasattr(user, "name") else sid
                except Exception:
                    resolved_names[sid] = sid
        except Exception as e:
            logger.warning("Failed to resolve student names for broadcast: %s", e)

        # Broadcast student_verified for each present student
        for sid in present_student_ids:
            try:
                payload = build_student_verified_payload(
                    student_id=sid,
                    student_name=resolved_names.get(sid, sid),
                    source="smartboard_tap",
                )
                await manager.broadcast_to_attendance(session_id, payload)
            except Exception as e:
                logger.warning(
                    "AttendanceService: broadcast student_verified failed for %s: %s", sid, e
                )

        # Broadcast count update
        try:
            count_payload = build_count_update_payload(
                present=marked_present,
                absent=marked_absent,
                pending=0,
            )
            await manager.broadcast_to_attendance(session_id, count_payload)
        except Exception as e:
            logger.warning("AttendanceService: broadcast count update failed: %s", e)

        # Broadcast ATTENDANCE_MARKED for backward-compat
        try:
            await manager.broadcast_to_attendance(
                session_id,
                {
                    "type": "ATTENDANCE_MARKED",
                    "session_id": session_id,
                    "present_count": marked_present,
                    "absent_count": marked_absent,
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )
        except Exception as e:
            logger.warning("AttendanceService: broadcast ATTENDANCE_MARKED failed: %s", e)

        if finalized:
            try:
                await manager.broadcast_to_attendance(
                    session_id,
                    {
                        "type": "attendance_submitted",
                        "session_id": session_id,
                        "present": marked_present,
                        "absent": marked_absent,
                        "timestamp": datetime.now(UTC).isoformat(),
                    },
                )
            except Exception as e:
                logger.warning("AttendanceService: broadcast attendance_submitted failed: %s", e)


# Module-level singleton
attendance_engine = AttendanceEngine()
