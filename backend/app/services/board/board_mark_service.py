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
from datetime import UTC, datetime, timedelta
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
    async def assert_board_session_binding(session: Any, board_id: str) -> None:
        """SMARTBOARD-002: a board may only mark/submit its OWN session.

        Both the REST and WebSocket paths funnel through mark_students(), so
        this is the convergence point for the ownership check. It fails closed
        for any real (string) binding that does not match the authenticated
        board. Mock/synthetic sessions without string bindings are left to the
        caller's own checks.
        """
        bound_board = getattr(session, "board_id", None)
        if isinstance(bound_board, str) and bound_board and bound_board != board_id:
            raise ValueError("BOARD_SESSION_MISMATCH")

        room_id = getattr(session, "room_id", None)
        if isinstance(room_id, str) and room_id:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.core.tenancy.repository import scope_select
            from app.models.board_profile import BoardProfile

            async with get_session_factory()() as db:
                result = await db.execute(
                    scope_select(select(BoardProfile), BoardProfile).where(
                        BoardProfile.user_id == board_id
                    )
                )
                profile = result.scalar_one_or_none()
            profile_room = getattr(profile, "room_id", None)
            if isinstance(profile_room, str) and profile_room and profile_room != room_id:
                raise ValueError("BOARD_ROOM_MISMATCH")

    @staticmethod
    async def mark_students(
        session_id: str,
        present_student_ids: list[str],
        absent_student_ids: list[str],
        board_id: str,
        finalize: bool = True,
        enforce_binding: bool = False,
    ) -> dict[str, Any]:
        """Mark attendance for a list of present and absent students.

        Args:
            session_id: Active session ID.
            present_student_ids: Student IDs marked present.
            absent_student_ids: Student IDs marked absent.
            board_id: SmartBoard device ID (for audit trail).
            finalize: If True, marks session as submitted (locks attendance).
                     If False (Save draft), writes records without locking.
            enforce_binding: SMARTBOARD-002. When True, refuse a session that
                     is not bound to this board. Board REST/WS callers must set
                     this; faculty/manual paths that also use this service set
                     it False because their identity is the faculty account.

        Returns:
            dict with counts and success status.
        """
        from app.repositories.attendance_repository import AttendanceRepository
        from app.repositories.session_repository import SessionRepository

        # 1. Validate session exists and is ACTIVE/IGNITING, or CLOSED within grace period
        session = await SessionRepository().find_one(id=session_id)
        if not session:
            raise ValueError("SESSION_NOT_FOUND")

        # SMARTBOARD-002: refuse to mark a session that is not bound to this
        # board (by board id or by the board's assigned room). Only board
        # callers opt in; faculty/manual paths use their own authorization.
        if enforce_binding:
            await BoardMarkService.assert_board_session_binding(session, board_id)

        is_active = session.status in ("active", "ACTIVE", "igniting", "IGNITING")
        is_recently_closed = False
        if not is_active and session.status in ("closed", "CLOSED") and session.ended_at:
            now = datetime.now(UTC)
            ended = session.ended_at
            if ended.tzinfo is None:
                ended = ended.replace(tzinfo=UTC)
            from app.core.timekernel.policy import session_time_policy

            grace_window = ended + timedelta(
                minutes=session_time_policy().offline_sync_grace_minutes
            )
            if now <= grace_window:
                is_recently_closed = True
                logger.info(
                    "BoardMark: accepting submission for recently-closed session %s "
                    "(ended %s, grace until %s)",
                    session_id,
                    ended.isoformat(),
                    grace_window.isoformat(),
                )

        if not is_active and not is_recently_closed:
            raise ValueError("SESSION_INACTIVE")

        repo = AttendanceRepository()
        marked_present = 0
        marked_absent = 0
        failed_present: list[str] = []
        failed_absent: list[str] = []

        # Ensure the id sequence is ahead of the table max so PK collisions
        # (a silent-data-loss bug) cannot happen. Cheap SELECT + optional setval.
        await repo.ensure_sequence_ahead()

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
                failed_present.append(student_id)
                logger.error("Board mark present failed for %s: %s", student_id, e)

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
                failed_absent.append(student_id)
                logger.error("Board mark absent failed for %s: %s", student_id, e)

        failed_count = len(failed_present) + len(failed_absent)
        total_requested = len(present_student_ids) + len(absent_student_ids)
        partial_failure = failed_count > 0

        if partial_failure:
            logger.error(
                "Board mark PARTIAL FAILURE: session=%s written=%d failed=%d "
                "(present_failed=%d absent_failed=%d). Check attendance_records "
                "sequence integrity. Some student records were NOT stored.",
                session_id,
                marked_present + marked_absent,
                failed_count,
                len(failed_present),
                len(failed_absent),
            )

        # 4. Mark session as submitted if finalizing
        if finalize:
            try:
                if session.submitted_at is None:
                    session.submitted_at = datetime.now(UTC)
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
            "Board marked attendance: session=%s present=%d absent=%d board=%s "
            "finalize=%s failed=%d",
            session_id,
            marked_present,
            marked_absent,
            board_id,
            finalize,
            failed_count,
        )

        return {
            "success": not partial_failure,
            "partial_failure": partial_failure,
            "session_id": session_id,
            "present": marked_present,
            "absent": marked_absent,
            "total": marked_present + marked_absent,
            "requested_total": total_requested,
            "failed_count": failed_count,
            "failed_present": failed_present,
            "failed_absent": failed_absent,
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
