"""
Reactive Attendance Service - The "Trust & Stream" Core.
Orchestrates high-speed validation and triggers the SmartBoard "Magic Sync".
"""

import logging
from datetime import UTC, datetime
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
        Includes Smart Security (Anti-Proxy, Geofencing) and Auto-Termination.
        """
        import time
        from app.services.active_sessions_service import ActiveSessionsService
        from app.core.redis import redis_client

        current_ms = int(time.time() * 1000)
        device_id = device_info.get("device_id")

        # 1. Idempotency Check (Anti-Double-Marking)
        # Check if student already marked for this session to prevent duplicate increments
        audit_doc_id = f"{student_id}_{session_id}"
        existing_attendance = await db.collection("student_attendance").document(audit_doc_id).get()
        if existing_attendance.exists:
            return {
                "status": "success",
                "message": "Attendance already recorded for this session.",
                "student_id": student_id,
                "trust_score": existing_attendance.to_dict().get("trust_score", 100),
            }

        # 2. Smart Security: Hardware Binding (Anti-Proxy v2.0)
        # Goal: One Student <-> One Device per session
        if redis_client and device_id:
            # A. Student-to-Device Lock (Prevent one student using multiple phones)
            student_lock_key = f"attendance:student_lock:{session_id}:{student_id}"
            bound_device = await redis_client.get(student_lock_key)
            if bound_device and bound_device != device_id:
                logger.warning("🚫 PROXY ALERT: Student %s tried switching devices (%s -> %s)", student_id, bound_device, device_id)
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "PROXY_ATTEMPT",
                        "message": "Account sharing detected. You can only mark attendance from your first device."
                    }
                )

            # B. Device-to-Student Lock (Prevent one phone marking for multiple students)
            device_lock_key = f"attendance:device_lock:{session_id}:{device_id}"
            bound_student = await redis_client.get(device_lock_key)
            if bound_student and bound_student != student_id:
                logger.warning("🚫 PROXY ALERT: Device %s tried marking for multiple students (%s then %s)", device_id, bound_student, student_id)
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "PROXY_ATTEMPT",
                        "message": "This device has already been used to mark attendance for another student."
                    }
                )

            # C. Set both locks (1 hour TTL)
            async with redis_client.pipeline(transaction=True) as pipe:
                await pipe.set(student_lock_key, device_id, ex=3600)
                await pipe.set(device_lock_key, student_id, ex=3600)
                await pipe.execute()

        # 3. Identity & Session Verification
        session_service = SessionService()
        session = await session_service.get_and_verify_session_for_attendance(
            session_id, scan_timestamp_ms=current_ms, is_offline=is_offline
        )

        # 4. Rotating QR Token Validation (Redis Fast Path)
        qr_valid, error_msg, active_session_data = await ActiveSessionsService.validate_token_against_session(
            token=qr_token, session_id=session_id
        )

        if not qr_valid and not is_offline:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_QR",
                    "message": error_msg or "The QR code has expired or is invalid.",
                },
            )

        # 5. Trust Engine Execution (Stateless Geofencing)
        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=location_data,
            expected_context={
                "student_id": student_id,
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

        # 6. Smart Check: Late Marking (10-minute grace period)
        is_late = False
        if active_session_data:
            ignition_time_str = active_session_data.get("ignition_time")
            if ignition_time_str:
                try:
                    from dateutil.parser import parse
                    ignition_time = parse(ignition_time_str)
                    # Use current time in UTC
                    now = datetime.now(UTC)
                    # If more than 10 minutes (600 seconds) have passed since ignition
                    if (now - ignition_time).total_seconds() > 600:
                        is_late = True
                        trust_result["flags"].append("LATE_MARKING")
                        logger.info("⏰ Student %s is marking LATE for session %s", student_id, session_id)
                except Exception as e:
                    logger.warning("Failed to parse ignition_time for late check: %s", e)

        # 7. The "Magic Sync" Atomic Operation (v6.0 Optimized)
        # A. Update the reactive attendees list (Triggers real-time UI)
        # B. Increment session count & Check for completion (Auto-End)
        # C. Update the audit trail (Persistence)
        batch = db.batch()

        # A. Fetch student name once
        student_doc = await db.collection("students").document(student_id).get()
        student_name = student_doc.to_dict().get("name", "Unknown") if student_doc.exists else "Unknown"

        attendance_payload = {
            "student_id": student_id,
            "studentName": student_name,
            "status": "PRESENT",
            "is_late": is_late,
            "timestamp": SERVER_TIMESTAMP,
            "trust_score": trust_result["score"],
            "device_id": device_id,
        }

        # B. Path: /ActiveSessions/{session_id}/Attendance/{student_id}
        reactive_ref = db.collection("ActiveSessions").document(session_id).collection("Attendance").document(student_id)
        batch.set(reactive_ref, attendance_payload)

        # C. Path: /student_attendance/{audit_doc_id}
        audit_ref = db.collection("student_attendance").document(audit_doc_id)
        batch.set(audit_ref, {
            **attendance_payload,
            "session_id": session_id,
            "faculty_id": session.get("faculty_id"),
            "flags": trust_result.get("flags", []),
            "gps_distance": trust_result.get("trust_gps_distance"),
        })

        await batch.commit()

        # 7. Atomic Counter Update & Auto-Termination
        # This occurs AFTER the batch commit to ensure the student is actually recorded first.
        session_completed = await ActiveSessionsService.increment_attendance_and_check_completion(session_id)

        logger.info(
            "⚡ Attendance Sync: %s in %s (Trust: %d) | Completed: %s",
            student_id, session_id, trust_result["score"], session_completed
        )

        return {
            "status": "success",
            "message": "Attendance marked successfully." + (" Class full, session ended." if session_completed else ""),
            "student_id": student_id,
            "trust_score": trust_result["score"],
            "session_completed": session_completed
        }

    @staticmethod
    async def verify_attendance(
        session_id: str,
        student_id: str,
        student_name: str,
        scanned_token: str,
        grid_index: int = 0,
        # v6.1 Spatial Auth — Trust Engine inputs
        gps_latitude: float | None = None,
        gps_longitude: float | None = None,
        gps_accuracy: float = 1.0,
        device_fingerprint: str | None = None,
        client_timestamp_ms: int | None = None,
        is_offline: bool = False,
        biometric_verified: bool = False,
        integrity_token: str | None = None,
        integrity_nonce: str | None = None,
        ingress_time_ms: int | None = None,
    ) -> dict[str, Any]:
        """
        Protocol v6.1 — Secure QR + Spatial Auth Verification.

        Order of validation:
          1. Active session exists
          2. QR token format prefix
          3. HMAC + 7-second time window (cryptographic)
          4. Payload consistency (session_id matches)
          5. Idempotency (already marked?)
          6. Anti-Proxy device locks (Redis)
          7. Trust Engine (GPS geofence + QR + Integrity → score → verdict)
          8. Atomic commit (reactive bus + audit trail)
          9. WebSocket notification
         10. Counter update + auto-termination
        """
        import time
        from app.services.active_sessions_service import ActiveSessionsService
        from app.utils.token_generator import TokenGenerator
        from app.core.redis import redis_client

        # 1. Fetch Session and Secret
        active_session = await ActiveSessionsService.get_active_session(session_id)
        if not active_session or active_session.get("status") != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "SESSION_NOT_ACTIVE", "message": "The session is no longer active."},
            )

        session_secret = active_session.get("session_secret")
        if not session_secret:
            # Defensive: an active session without a secret cannot validate scans.
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error": "SESSION_MISCONFIGURED", "message": "Session secret missing."},
            )

        # 2. Token Format Validation (Prefix check)
        if not scanned_token.startswith("IATT::"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "INVALID_QR_FORMAT", "message": "Token must start with IATT::"},
            )

        # 3. Cryptographic Validation (HMAC + Edge-Timestamped drift window).
        # Use the middleware-captured ingress time (set in main.py) so server
        # queue/handler latency does NOT eat into the student's drift budget.
        is_valid, payload, error_msg = TokenGenerator.validate_token(
            scanned_token,
            session_secret,
            current_timestamp_ms=ingress_time_ms,
        )
        if not is_valid:
            error_code = "HMAC_MISMATCH"
            if any(x in error_msg.lower() for x in ["expired", "future", "skew"]):
                error_code = "TOKEN_EXPIRED"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": error_code, "message": error_msg},
            )

        # 4. Payload Consistency Check
        if payload.get("session_id") != session_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "INVALID_QR_FORMAT", "message": "Token session ID mismatch"},
            )

        # 5. Idempotency Check (already marked?)
        audit_doc_id = f"{student_id}_{session_id}"
        existing = await db.collection("student_attendance").document(audit_doc_id).get()
        if existing.exists:
            return {
                "success": True,
                "status": "PRESENT",
                "trust_score": existing.to_dict().get("trust_score", 0),
                "message": "Attendance already marked for this session.",
            }

        # 6. Anti-Proxy Device Locks (one student ↔ one device per session)
        if redis_client and device_fingerprint:
            student_lock_key = f"attendance:student_lock:{session_id}:{student_id}"
            bound_device = await redis_client.get(student_lock_key)
            if bound_device and bound_device != device_fingerprint:
                logger.warning(
                    "🚫 PROXY ALERT: student %s switched devices (%s -> %s)",
                    student_id, bound_device, device_fingerprint,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "PROXY_ATTEMPT",
                        "message": "Account sharing detected. You can only mark attendance from your registered device.",
                    },
                )
            device_lock_key = f"attendance:device_lock:{session_id}:{device_fingerprint}"
            bound_student = await redis_client.get(device_lock_key)
            if bound_student and bound_student != student_id:
                logger.warning(
                    "🚫 PROXY ALERT: device %s used for multiple students (%s then %s)",
                    device_fingerprint, bound_student, student_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "PROXY_ATTEMPT",
                        "message": "This device has already been used to mark attendance for another student.",
                    },
                )
            async with redis_client.pipeline(transaction=True) as pipe:
                await pipe.set(student_lock_key, device_fingerprint, ex=3600)
                await pipe.set(device_lock_key, student_id, ex=3600)
                await pipe.execute()

        # 7. Trust Engine — GPS geofence + QR + Integrity → trust score & verdict
        proximity_data: dict[str, Any] = {}
        if gps_latitude is not None and gps_longitude is not None:
            proximity_data["gps"] = {
                "latitude": gps_latitude,
                "longitude": gps_longitude,
                "accuracy": gps_accuracy,
            }

        expected_context = {
            "student_id": student_id,
            "room_id": active_session.get("classroom_id"),
            "latitude": active_session.get("expected_latitude"),
            "longitude": active_session.get("expected_longitude"),
        }

        # Build integrity verdict if Play Integrity tokens provided
        integrity_verdict: dict[str, Any] | None = None
        if integrity_token and integrity_nonce:
            integrity_verdict = {
                "valid": True,
                "token": integrity_token,
                "nonce": integrity_nonce,
            }

        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=True,  # we got past step 3 → QR cryptographically valid
            proximity_data=proximity_data,
            expected_context=expected_context,
            integrity_verdict=integrity_verdict,
        )

        verdict = trust_result.get("status", "REJECT")
        trust_score = trust_result.get("score", 0)
        flags = list(trust_result.get("flags", []))

        if not biometric_verified:
            flags.append("NO_BIOMETRIC")

        if verdict == "REJECT":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "TRUST_REJECTED",
                    "message": "Verification failed. Ensure you are inside the classroom geofence.",
                    "trust_score": trust_score,
                    "flags": flags,
                },
            )

        attendance_status = "PRESENT" if verdict == "ACCEPT" else "SUSPICIOUS"

        # 8. Atomic Write
        batch = db.batch()
        attendance_payload = {
            "student_id": student_id,
            "studentName": student_name,
            "status": attendance_status,
            "timestamp": SERVER_TIMESTAMP,
            "trust_score": trust_score,
            "grid_index": grid_index,
            "session_id": session_id,
            "verified_via": "smartboard_qr_v6.1",
            "device_fingerprint": device_fingerprint,
            "gps_latitude": gps_latitude,
            "gps_longitude": gps_longitude,
            "gps_accuracy": gps_accuracy,
            "biometric_verified": biometric_verified,
            "client_timestamp_ms": client_timestamp_ms or int(time.time() * 1000),
            "flags": flags,
        }

        reactive_ref = (
            db.collection("ActiveSessions")
            .document(session_id)
            .collection("Attendance")
            .document(student_id)
        )
        batch.set(reactive_ref, attendance_payload)

        audit_ref = db.collection("student_attendance").document(audit_doc_id)
        batch.set(
            audit_ref,
            {
                **attendance_payload,
                "faculty_id": active_session.get("faculty_id"),
                "gps_distance": trust_result.get("trust_gps_distance"),
            },
        )

        await batch.commit()

        # 9. Counter Update & Auto-Termination (non-fatal — counter can lag, data is in audit)
        try:
            await ActiveSessionsService.increment_attendance_and_check_completion(session_id)
        except Exception:
            logger.exception(
                "Counter increment failed (non-fatal) — session=%s student=%s",
                session_id, student_id,
            )

        logger.info(
            "⚡ Attendance Verified: %s in %s | verdict=%s trust=%d flags=%s",
            student_id, session_id, attendance_status, trust_score, flags,
        )

        return {
            "success": True,
            "status": attendance_status,
            "trust_score": trust_score,
            "flags": flags,
            "message": f"Attendance marked as {attendance_status}",
        }
