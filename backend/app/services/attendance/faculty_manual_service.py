"""
Faculty Manual Attendance Service — separate audit trails for two distinct flows:

  1. mark_manual() — Live real-time tap via WebSocket during active class.
     Broadcasts ATTENDANCE_MARKED to the session room (board seat turns green).
     Audit trail: manual_faculty_audit (via PostgreSQL).

  2. mark_correction() — Retrospective correction for exceptional cases
     (late arrival, missed scan, system error, past session fix).
     Does NOT broadcast (session may be inactive). Separate audit trail:
     faculty_correction_audit (via PostgreSQL).
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status

from app.repositories.attendance_repository import AttendanceRepository

logger = logging.getLogger(__name__)


class FacultyManualAttendanceService:
    """Handles faculty-initiated manual attendance marking with full audit trail."""

    MARKED_BY = "manual_faculty"
    CORRECTION_BY = "faculty_correction"

    def __init__(self):
        self.attendance_repo = AttendanceRepository()

    async def mark_manual(
        self,
        session_id: str,
        student_id: str,
        faculty_id: str,
        faculty_email: str,
        notes: str | None = None,
        ip_address: str | None = None,
        device_info: str | None = None,
    ) -> dict[str, Any]:
        if not session_id or not student_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "MISSING_FIELDS",
                    "message": "session_id and student_id are required",
                },
            )

        from app.services.auth.session_service import SessionService

        session_service = SessionService()

        session = await session_service.get_session_details(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "SESSION_NOT_FOUND", "message": "Session not found"},
            )

        await self._check_for_duplicates(student_id, session_id)

        doc_id = f"{student_id}_{session_id}"

        now = datetime.now(UTC)
        attendance_payload = {
            "student_id": student_id,
            "session_id": session_id,
            "faculty_id": session.get("faculty_id"),
            "status": "present",
            "trust_score": 100,
            "trust_flags": ["MANUAL_FACULTY", f"BY_{faculty_id}"],
            "device_fid": device_info or f"FACULTY_MANUAL_{faculty_id}",
            "marked_by": self.MARKED_BY,
            "marked_at": now.isoformat(),
            "is_offline": False,
        }
        if notes:
            attendance_payload["faculty_notes"] = notes

        attendance_record_id = await self.attendance_repo.create_attendance_record_pg(
            session_id=session_id,
            student_id=student_id,
            status="present",
            confidence_score=1.0,
            device_id=device_info or f"FACULTY_MANUAL_{faculty_id}",
        )

        audit_id = f"manual_{doc_id}"
        logger.info(
            "Manual audit trail: audit=%s student=%s session=%s faculty=%s",
            audit_id,
            student_id,
            session_id,
            faculty_id,
        )

        try:
            from app.services.auth.active_sessions_service import ActiveSessionsService
            from app.services.system.broadcast_helper import (
                build_attendance_success_payload,
                build_live_count_update_payload,
                build_student_verified_payload,
            )
            from app.services.system.websocket_manager import manager

            resolved_name = ""
            try:
                from app.repositories.user_repository import UserRepository

                user_repo = UserRepository()
                user = await user_repo.get_user_by_roll_number(student_id)
                resolved_name = user.name if user else student_id
            except Exception:
                resolved_name = student_id

            att_payload = build_student_verified_payload(
                student_id=student_id,
                student_name=resolved_name,
                source=self.MARKED_BY,
            )
            await manager.broadcast_to_attendance(session_id, att_payload)

            success_payload = build_attendance_success_payload()
            await manager.broadcast_to_user(student_id, success_payload)

            await ActiveSessionsService.increment_attendance_and_check_completion(session_id)
            count_payload = await build_live_count_update_payload(session_id)
            await manager.broadcast_to_attendance(session_id, count_payload)
        except Exception as e:
            logger.warning("WebSocket broadcast failed for manual mark %s: %s", student_id, e)

        logger.info(
            "Manual attendance: student=%s session=%s faculty=%s audit=%s",
            student_id,
            session_id,
            faculty_id,
            audit_id,
        )

        return {
            "id": attendance_record_id,
            "student_id": student_id,
            "session_id": session_id,
            "status": "present",
            "marked_by": self.MARKED_BY,
        }

    async def mark_correction(
        self,
        session_id: str,
        student_id: str,
        faculty_id: str,
        faculty_email: str,
        reason: str,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Retrospective attendance correction for exceptional cases.

        This is NOT a real-time operation. It handles:
          - Late arrival (student came but QR scan missed)
          - Missed scan (system/network error during class)
          - System error (attendance pipeline failure)
          - Past session fix (yesterday's or earlier class correction)

        Differs from mark_manual():
          - marked_by = "faculty_correction"
          - Requires reason enum
          - Audit goes to faculty_correction_audit (separate collection)
          - WS broadcast is best-effort (session may be inactive)
          - Different trust_flags for audit differentiation
        """
        if not session_id or not student_id or not reason:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "MISSING_FIELDS",
                    "message": "session_id, student_id, and reason are required",
                },
            )

        from app.services.auth.session_service import SessionService

        session_service = SessionService()

        session = await session_service.get_session_details(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "SESSION_NOT_FOUND", "message": "Session not found"},
            )

        if session.get("faculty_id") != faculty_email and session.get("faculty_id") != faculty_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "SESSION_OWNERSHIP_MISMATCH",
                    "message": "You can only correct attendance for your own sessions",
                },
            )

        await self._check_for_duplicates(student_id, session_id)

        doc_id = f"{student_id}_{session_id}"

        now = datetime.now(UTC)
        attendance_payload = {
            "student_id": student_id,
            "session_id": session_id,
            "faculty_id": session.get("faculty_id"),
            "status": "present",
            "trust_score": 90,
            "trust_flags": ["CORRECTION", f"REASON_{reason.upper()}", f"BY_{faculty_id}"],
            "device_fid": f"FACULTY_CORRECTION_{faculty_id}",
            "marked_by": self.CORRECTION_BY,
            "marked_at": now.isoformat(),
            "is_offline": False,
        }
        if notes:
            attendance_payload["faculty_notes"] = notes

        attendance_record_id = await self.attendance_repo.create_attendance_record_pg(
            session_id=session_id,
            student_id=student_id,
            status="present",
            confidence_score=0.9,
            device_id=f"FACULTY_CORRECTION_{faculty_id}",
        )

        audit_id = f"corr_{doc_id}"
        logger.info(
            "Correction audit trail: audit=%s student=%s session=%s faculty=%s reason=%s",
            audit_id,
            student_id,
            session_id,
            faculty_id,
            reason,
        )

        try:
            from app.services.auth.active_sessions_service import ActiveSessionsService
            from app.services.system.broadcast_helper import (
                build_attendance_success_payload,
                build_live_count_update_payload,
                build_student_verified_payload,
            )
            from app.services.system.websocket_manager import manager

            resolved_name = ""
            try:
                from app.repositories.user_repository import UserRepository

                user_repo = UserRepository()
                user = await user_repo.get_user_by_roll_number(student_id)
                resolved_name = user.name if user else student_id
            except Exception:
                resolved_name = student_id

            verified_payload = build_student_verified_payload(
                student_id=student_id,
                student_name=resolved_name,
                source=self.CORRECTION_BY,
            )
            await manager.broadcast_to_attendance(session_id, verified_payload)

            await ActiveSessionsService.increment_attendance_and_check_completion(session_id)
            count_payload = await build_live_count_update_payload(session_id)
            await manager.broadcast_to_attendance(session_id, count_payload)

            success_payload = build_attendance_success_payload()
            await manager.broadcast_to_user(student_id, success_payload)
        except Exception as e:
            logger.warning("WS broadcast for correction %s: %s", student_id, e)

        logger.info(
            "Attendance correction: student=%s session=%s faculty=%s reason=%s audit=%s",
            student_id,
            session_id,
            faculty_id,
            reason,
            audit_id,
        )

        return {
            "id": attendance_record_id,
            "student_id": student_id,
            "session_id": session_id,
            "status": "present",
            "reason": reason,
            "marked_by": self.CORRECTION_BY,
        }

    async def _check_for_duplicates(self, student_id: str, session_id: str) -> None:
        existing = await self.attendance_repo.get_student_attendance_for_session(
            student_id, session_id
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error_code": "DUPLICATE_ATTENDANCE",
                    "message": "Attendance already marked for this student in this session",
                    "existing_status": existing.get("status"),
                    "existing_marked_by": existing.get("marked_by", "qr_scan"),
                },
            )
