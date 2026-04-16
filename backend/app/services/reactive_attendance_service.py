"""
Reactive Attendance Service - The "Trust & Stream" Core.
Orchestrates high-speed validation and triggers the SmartBoard "Magic Sync".
"""

import logging
from typing import Any

from fastapi import HTTPException, status

from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.session_service import SessionService
from app.services.trust_engine import TrustEngine
from app.utils.totp_validator import TOTPValidator

logger = logging.getLogger(__name__)


class ReactiveAttendanceService:
    """
    Implements the "Trust & Stream" ideology:
    1. Stateless Validation (Trust Engine).
    2. Reactive Write (Firestore Sub-collection).
    3. Audit Persistence (Audit Collection).
    """

    @staticmethod
    async def mark_attendance(
        session_id: str,
        student_id: str,
        qr_token: str,
        location_data: dict[str, Any],
        device_info: dict[str, Any],
        is_offline: bool = False,
    ) -> dict[str, Any]:
        """
        High-speed entry point for student attendance.
        """
        import time

        current_ms = int(time.time() * 1000)

        # 1. Identity & Session Verification
        # 1.1 Hardware Binding Enforcement (Zero-Trust)
        if not is_offline:
            from app.repositories.user_repository import UserRepository

            user_repo = UserRepository()
            student_profile = await user_repo.get_by_id(student_id)

            device_id = device_info.get("device_id")
            if student_profile:
                registered_device = student_profile.get("device_id")
                if registered_device and device_id and registered_device != device_id:
                    logger.warning(
                        "SECURITY ALERT: Student %s attempted to mark attendance from unauthorized device %s",
                        student_id,
                        device_id,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={
                            "error_code": "UNAUTHORIZED_DEVICE",
                            "message": "This device is not authorized to mark attendance. Please use your registered phone.",
                        },
                    )

        session_service = SessionService()
        session = await session_service.get_and_verify_session_for_attendance(
            session_id, scan_timestamp_ms=current_ms, is_offline=is_offline
        )

        # 2. Strict QR/TOTP Validation
        session_secret = session.get("session_secret")
        if not session_secret:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "SESSION_MISCONFIGURED",
                    "message": "Session secret missing.",
                },
            )

        qr_valid = TOTPValidator.validate_token(secret=session_secret, token=qr_token)

        if not qr_valid and not is_offline:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_QR",
                    "message": "The QR code has expired or is invalid.",
                },
            )

        # 3. Trust Engine Execution (Stateless Math)
        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=location_data,
            expected_context={
                "room_id": session.get("classroom_id"),
                "latitude": session.get("expected_latitude"),
                "longitude": session.get("expected_longitude"),
            },
        )

        if trust_result["status"] == "REJECT":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "TRUST_REJECTED",
                    "message": "Verification failed. Ensure you are in the classroom.",
                    "flags": trust_result.get("flags", []),
                },
            )

        # 4. The "Magic Sync" Atomic Operation (v3.1 Reactive)
        # We perform a batch write:
        # A. Update the reactive sub-collection (Triggers SmartBoard UI)
        # B. Update the audit trail (For historical records)
        batch = db.batch()

        # A. The Reactive Hook (Targeted by SmartBoard & Mobile Live Monitor)
        # Path: /ActiveSessions/{session_id}/attendees/{student_id}
        reactive_ref = (
            db.collection("ActiveSessions")
            .document(session_id)
            .collection("attendees")
            .document(student_id)
        )

        # v3.1 Optimization: Fetch student name once for the real-time UI
        # (Mobile app needs this for the Live Attendance List)
        student_doc = await db.collection("students").document(student_id).get()
        student_name = (
            student_doc.to_dict().get("name", "Unknown") if student_doc.exists else "Unknown"
        )

        attendance_payload = {
            "student_id": student_id,
            "studentName": student_name,  # Field name required by mobile team
            "status": "PRESENT",
            "timestamp": SERVER_TIMESTAMP,
            "trust_score": trust_result["score"],
            "device_id": device_info.get("device_id"),
        }
        batch.set(reactive_ref, attendance_payload)

        # B. The Persistent Audit (Historical Record)
        # doc_id: {student_id}_{session_id} for strict idempotency
        audit_doc_id = f"{student_id}_{session_id}"
        audit_ref = db.collection("student_attendance").document(audit_doc_id)
        batch.set(
            audit_ref,
            {
                **attendance_payload,
                "session_id": session_id,
                "faculty_id": session.get("faculty_id"),  # CRITICAL for Security Rules
                "flags": trust_result.get("flags", []),
                "gps_distance": trust_result.get("trust_gps_distance"),
            },
            merge=True,
        )

        await batch.commit()

        logger.info(
            "⚡ Reactive Sync: Attendance recorded for %s in session %s (Trust: %d)",
            student_id,
            session_id,
            trust_result["score"],
        )

        return {
            "status": "success",
            "message": "Attendance validated and synced.",
            "student_id": student_id,
            "trust_score": trust_result["score"],
        }
