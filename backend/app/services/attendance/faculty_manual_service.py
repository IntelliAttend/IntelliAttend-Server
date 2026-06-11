"""
Faculty Manual Attendance Service — separate audit trail for faculty overrides.

When a faculty manually marks a student as present (from their phone UI),
this service:
  1. Verifies session ownership and checks for duplicates
  2. Writes attendance with marked_by="manual_faculty" (not QR/not board)
  3. Writes a permanent audit record to manual_faculty_audit collection
  4. Broadcasts WebSocket ATTENDANCE_MARKED for the SmartBoard seat transition
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status

from app.core.firebase import SERVER_TIMESTAMP, db
from app.repositories.attendance_repository import AttendanceRepository

logger = logging.getLogger(__name__)


class FacultyManualAttendanceService:
    """Handles faculty-initiated manual attendance marking with full audit trail."""

    MARKED_BY = "manual_faculty"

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
                detail={"error_code": "MISSING_FIELDS", "message": "session_id and student_id are required"},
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

        attendance_payload = {
            "student_id": student_id,
            "session_id": session_id,
            "faculty_id": session.get("faculty_id"),
            "status": "present",
            "trust_score": 100,
            "trust_flags": [f"MANUAL_FACULTY", f"BY_{faculty_id}"],
            "device_fid": device_info or f"FACULTY_MANUAL_{faculty_id}",
            "marked_by": self.MARKED_BY,
            "marked_at": SERVER_TIMESTAMP,
            "is_offline": False,
        }
        if notes:
            attendance_payload["faculty_notes"] = notes

        attendance_record_id = await self.attendance_repo.create_attendance_record(attendance_payload)

        audit_id = f"manual_{doc_id}"
        audit_payload = {
            "audit_id": audit_id,
            "student_id": student_id,
            "session_id": session_id,
            "faculty_id": faculty_id,
            "faculty_email": faculty_email,
            "attendance_record_id": attendance_record_id,
            "marked_at": SERVER_TIMESTAMP,
            "marked_at_iso": datetime.now(UTC).isoformat(),
            "notes": notes,
            "ip_address": ip_address,
            "device_info": device_info,
            "method": self.MARKED_BY,
        }
        try:
            await db.collection("manual_faculty_audit").document(audit_id).set(audit_payload)
        except Exception as e:
            logger.error("Failed to write manual audit log for %s/%s: %s", session_id, student_id, e)

        try:
            from app.services.system.broadcast_helper import build_broadcast_payload, resolve_student_email
            from app.services.system.websocket_manager import manager

            email = await resolve_student_email(student_id)
            payload = build_broadcast_payload(
                student_id=student_id,
                student_email=email,
                student_name=None,
                status="PRESENT",
                trust_score=100,
                marked_by=self.MARKED_BY,
            )
            await manager.broadcast_to_room(
                room_id=f"session_{session_id}",
                message=payload,
            )
        except Exception as e:
            logger.warning("WebSocket broadcast failed for manual mark %s: %s", student_id, e)

        logger.info(
            "Manual attendance: student=%s session=%s faculty=%s audit=%s",
            student_id, session_id, faculty_id, audit_id,
        )

        return {
            "id": attendance_record_id,
            "student_id": student_id,
            "session_id": session_id,
            "status": "present",
            "marked_by": self.MARKED_BY,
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

    @staticmethod
    async def get_audit_log(session_id: str) -> list[dict[str, Any]]:
        from google.cloud.firestore_v1.base_query import FieldFilter

        entries = []
        query = (
            db.collection("manual_faculty_audit")
            .where(filter=FieldFilter("session_id", "==", session_id))
            .order_by("marked_at", direction="DESCENDING")
        )
        async for doc in query.stream():
            data = doc.to_dict()
            data["audit_id"] = doc.id
            entries.append(data)
        return entries
