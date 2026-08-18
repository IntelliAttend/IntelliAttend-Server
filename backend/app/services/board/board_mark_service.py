"""
BoardMarkService — SmartBoard tap-to-mark attendance submission.

Converges on AttendanceRecord (PostgreSQL), the same canonical table that
FacultyManualAttendanceService.mark_manual() writes to. Before this service
existed, the board path wrote to SessionAttendee (wrong table) and broadcast
attendance_submitted (event nobody handles).

Every call to mark_students() broadcasts student_verified + ATTENDANCE_MARKED
so both faculty and SmartBoard clients stay in sync.
"""

import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)


class BoardMarkService:
    """Handles SmartBoard tap-to-mark attendance submission.

    Two callers:
      - WS handler: _handle_attendance_submit() in unified_ws.py
      - REST handler: submit_attendance() in board.py
    """

    MARKED_BY = "smartboard_tap"

    @staticmethod
    async def mark_students(
        session_id: str,
        present_student_ids: list[str],
        absent_student_ids: list[str],
        board_id: str,
        finalize: bool = True,
    ) -> dict[str, Any]:
        """Mark attendance for a list of present and absent students.

        Args:
            session_id: Active session ID.
            present_student_ids: Student IDs marked present.
            absent_student_ids: Student IDs marked absent.
            board_id: SmartBoard device ID (for audit trail).
            finalize: If True, marks session as submitted (locks attendance).
                     If False (Save draft), writes records without locking.

        Returns:
            dict with counts and success status.
        """
        from app.repositories.attendance_repository import AttendanceRepository
        from app.repositories.session_repository import SessionRepository

        # 1. Validate session exists and is ACTIVE/IGNITING, or CLOSED within grace period
        session = await SessionRepository().find_one(id=session_id)
        if not session:
            raise ValueError("SESSION_NOT_FOUND")

        is_active = session.status in ("active", "ACTIVE", "igniting", "IGNITING")
        is_recently_closed = False
        if not is_active and session.status in ("closed", "CLOSED") and session.ended_at:
            from datetime import UTC, datetime, timedelta
            now = datetime.now(UTC)
            ended = session.ended_at
            if ended.tzinfo is None:
                ended = ended.replace(tzinfo=UTC)
            grace_window = ended + timedelta(minutes=120)
            if now <= grace_window:
                is_recently_closed = True
                logger.info(
                    "BoardMark: accepting submission for recently-closed session %s "
                    "(ended %s, grace until %s)",
                    session_id, ended.isoformat(), grace_window.isoformat(),
                )

        if not is_active and not is_recently_closed:
            raise ValueError("SESSION_INACTIVE")

        repo = AttendanceRepository()
        marked_present = 0
        marked_absent = 0

        # 2. Write present students to AttendanceRecord
        for student_id in present_student_ids:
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
                logger.warning("Board mark present failed for %s: %s", student_id, e)

        # 3. Write absent students to AttendanceRecord
        for student_id in absent_student_ids:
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
                logger.warning("Board mark absent failed for %s: %s", student_id, e)

        # 4. Mark session as submitted if finalizing
        if finalize:
            try:
                if session.submitted_at is None:
                    session.submitted_at = datetime.now(UTC).replace(tzinfo=None)
                    await SessionRepository().update(session)
                    logger.info(
                        "Session %s attendance finalized at %s", session_id, session.submitted_at
                    )
            except Exception as e:
                logger.warning("Failed to mark session %s as submitted: %s", session_id, e)

        # 5. Broadcast events
        await BoardMarkService._broadcast_marks(
            session_id=session_id,
            present_student_ids=present_student_ids,
            absent_student_ids=absent_student_ids,
            marked_present=marked_present,
            marked_absent=marked_absent,
            board_id=board_id,
            finalized=finalize,
        )

        logger.info(
            "Board marked attendance: session=%s present=%d absent=%d board=%s finalize=%s",
            session_id,
            marked_present,
            marked_absent,
            board_id,
            finalize,
        )

        return {
            "success": True,
            "session_id": session_id,
            "present": marked_present,
            "absent": marked_absent,
            "total": marked_present + marked_absent,
            "finalized": finalize,
        }

    @staticmethod
    async def _broadcast_marks(
        session_id: str,
        present_student_ids: list[str],
        absent_student_ids: list[str],
        marked_present: int,
        marked_absent: int,
        board_id: str,
        finalized: bool = True,
    ) -> None:
        """Broadcast attendance events so all connected clients stay in sync.

        Sends up to four event types:
          1. student_verified — one per present student (faculty app updates card)
          2. attendance_updated — present/absent counts (both apps)
          3. ATTENDANCE_MARKED — backward-compat event for SmartBoard clients
          4. attendance_submitted — when finalized (faculty app shows submission status)
        """
        from app.services.system.broadcast_helper import (
            build_count_update_payload,
            build_student_verified_payload,
        )
        from app.services.system.websocket_manager import manager

        # Resolve student names for present students (best-effort)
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
                    source=BoardMarkService.MARKED_BY,
                )
                await manager.broadcast_to_attendance(session_id, payload)
            except Exception as e:
                logger.warning("Broadcast student_verified failed for %s: %s", sid, e)

        # Broadcast attendance_updated with final counts
        try:
            count_payload = build_count_update_payload(
                present=marked_present,
                absent=marked_absent,
                pending=0,
            )
            await manager.broadcast_to_attendance(session_id, count_payload)
        except Exception as e:
            logger.warning("Broadcast count update failed: %s", e)

        # Broadcast ATTENDANCE_MARKED for backward-compat SmartBoard clients
        try:
            compat_payload = {
                "type": "ATTENDANCE_MARKED",
                "session_id": session_id,
                "present_count": marked_present,
                "absent_count": marked_absent,
                "timestamp": datetime.now(UTC).isoformat(),
            }
            await manager.broadcast_to_attendance(session_id, compat_payload)
        except Exception as e:
            logger.warning("Broadcast ATTENDANCE_MARKED failed: %s", e)

        # Broadcast attendance_submitted when finalizing
        if finalized:
            try:
                submit_payload = {
                    "type": "attendance_submitted",
                    "session_id": session_id,
                    "present": marked_present,
                    "absent": marked_absent,
                    "timestamp": datetime.now(UTC).isoformat(),
                }
                await manager.broadcast_to_attendance(session_id, submit_payload)
                logger.info("Broadcast attendance_submitted for session %s", session_id)
            except Exception as e:
                logger.warning("Broadcast attendance_submitted failed: %s", e)
