"""
Reactive Attendance Service - The "Trust & Stream" Core.
Orchestrates high-speed validation and triggers the SmartBoard "Magic Sync".
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status

from app.services.auth.session_service import SessionService
from app.services.security.trust_engine import TrustEngine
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
    ) -> dict[str, Any]:
        """
        High-speed entry point for student attendance.
        Includes Smart Security (Anti-Proxy, Geofencing) and Auto-Termination.
        """
        import time
        from app.services.auth.active_sessions_service import ActiveSessionsService
        from app.core.redis import redis_client
        from app.repositories.attendance_repository import AttendanceRepository

        current_ms = int(time.time() * 1000)
        device_id = device_info.get("device_id")

        # 1. Idempotency Check (Anti-Double-Marking)
        # Check if student already marked for this session to prevent duplicate increments
        attendance_repo = AttendanceRepository()
        existing = await attendance_repo.get_student_attendance_for_session(student_id, session_id)
        if existing:
            return {
                "status": "success",
                "message": "Attendance already recorded for this session.",
                "student_id": student_id,
                "trust_score": existing.get("confidence_score", 1.0) if isinstance(existing, dict) else 100,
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
            session_id, scan_timestamp_ms=current_ms, is_offline=False
        )

        # 4. Rotating QR Token Validation (Redis Fast Path)
        qr_valid, error_msg, active_session_data = await ActiveSessionsService.validate_token_against_session(
            token=qr_token, session_id=session_id
        )

        if not qr_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_QR",
                    "message": error_msg or "The QR code has expired or is invalid.",
                },
            )

        # 5. Trust Engine Execution (Stateless Geofencing)
        # Resolve coordinates: try ActiveSession geofence first (new), then
        # session expected_lat/lng (legacy), then Redis active_session_data.
        geo = session.get("geofence") or {}
        lat = geo.get("lat") or session.get("expected_latitude")
        lng = geo.get("lng") or session.get("expected_longitude")
        if lat is None and active_session_data:
            lat = active_session_data.get("lat")
            lng = active_session_data.get("lng")

        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=location_data,
            expected_context={
                "student_id": student_id,
                "room_id": session.get("classroom_id"),
                "latitude": lat,
                "longitude": lng,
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
        
        # MIGRATION: Write to PostgreSQL instead of Firestore batch
        # Fetch student name for logging (optional)
        try:
            student_doc = await db.collection("students").document(student_id).get()
            student_name = student_doc.to_dict().get("name", "Unknown") if student_doc.exists else "Unknown"
        except Exception:
            student_name = "Unknown"

        attendance_payload = {
            "student_id": student_id,
            "studentName": student_name,
            "status": "PRESENT",
            "is_late": is_late,
            "timestamp": int(time.time() * 1000),
            "trust_score": trust_result["score"],
            "device_id": device_id,
            "session_id": session_id,
            "faculty_id": session.get("faculty_id"),
            "flags": trust_result.get("flags", []),
            "gps_distance": trust_result.get("trust_gps_distance"),
        }

        # Write to PostgreSQL attendance_records
        try:
            record_id = await attendance_repo.create_attendance_record_pg(
                session_id=session_id,
                student_id=student_id,
                status="present",
                confidence_score=float(trust_result["score"]) / 100.0,
                device_id=device_id,
                ip_address=None,
                user_agent=None,
            )
            
            if record_id:
                # Create audit log with full evidence
                await attendance_repo.create_attendance_audit_pg(
                    attendance_record_id=record_id,
                    event_type="manual_mark",
                    evidence_data=attendance_payload,
                )
                logger.info(
                    "Attendance recorded in PostgreSQL: %s/%s (record_id=%s, trust=%d)",
                    student_id,
                    session_id,
                    record_id,
                    trust_result["score"],
                )
        except Exception as e:
            logger.error(
                "Failed to write attendance to PostgreSQL for %s/%s: %s",
                student_id,
                session_id,
                e,
            )
        
        # Real-time UI notification via WebSocket (Zero-Cost)
        try:
            from app.services.system.broadcast_helper import (
                build_student_verified_payload,
                build_attendance_success_payload,
            )
            from app.services.system.websocket_manager import manager

            verified_payload = build_student_verified_payload(
                student_id=student_id,
                student_name=student_name or "",
                source="qr",
            )
            await manager.broadcast_to_attendance(session_id, verified_payload)

            success_payload = build_attendance_success_payload()
            await manager.broadcast_to_user(student_id, success_payload)
        except Exception as e:
            logger.warning("WebSocket broadcast failed in reactive service: %s", e)

        # 7. Atomic Counter Update & Auto-Termination
        # This occurs AFTER the batch commit to ensure the student is actually recorded first.
        session_completed = await ActiveSessionsService.increment_attendance_and_check_completion(session_id)
        try:
            from app.services.system.broadcast_helper import build_live_count_update_payload
            from app.services.system.websocket_manager import manager

            count_payload = await build_live_count_update_payload(session_id)
            await manager.broadcast_to_attendance(session_id, count_payload)
        except Exception as e:
            logger.warning("WebSocket count broadcast failed in reactive service: %s", e)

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
        is_rooted: bool = False,
        biometric_verified: bool = False,
        integrity_token: str | None = None,
        integrity_nonce: str | None = None,
        ingress_time_ms: int | None = None,
        # v6.2 Hardware-Bound additions
        signature: str | None = None,
        signature_nonce: str | None = None,
        platform: str | None = None,
        monotonic_timestamp_ms: int | None = None,
        reboot_seq: int | None = None,
        was_offline: bool = False,
        client_version: str | None = None,
        signed_payload_string: str | None = None,
    ) -> dict[str, Any]:
        """
        Protocol v6.2 — Hardware-Bound Secure QR + Spatial Auth Verification.

        Order of validation:
          0. Gate 0: Keystore signature verification (Hardware Proof)
          1. Active session exists
          2. QR token format prefix
          3. HMAC + 7-second time window (cryptographic)
          4. Payload consistency (session_id matches)
          5. Idempotency (already marked?)
          6. Anti-Proxy device locks (Redis)
          7. Hard GPS veto (distance > geofence radius → immediate REJECT)
          8. Monotonic clock drift verification (time tamper detection)
          9. Trust Engine (GPS geofence + QR + Integrity + offline cap → verdict)
          10. Atomic commit (reactive bus + audit trail)
          11. WebSocket notification
          12. Counter update + auto-termination
        """
        import math
        import time
        from app.services.auth.active_sessions_service import ActiveSessionsService
        from app.utils.token_generator import TokenGenerator
        from app.core.redis import redis_client

        # ── Version enforcement helper ────────────────────────────────────
        MINIMUM_SIGNATURE_VERSION = "2.0.0"

        def _version_gte(version: str | None, minimum: str) -> bool:
            if not version:
                return False
            try:
                v_parts = [int(x) for x in version.split(".")]
                m_parts = [int(x) for x in minimum.split(".")]
                for v, m in zip(v_parts, m_parts):
                    if v > m:
                        return True
                    if v < m:
                        return False
                return len(v_parts) >= len(m_parts)
            except (ValueError, TypeError):
                return False

        # 0. Gate 0 — Keystore Signature Verification
        gate0_required = _version_gte(client_version, MINIMUM_SIGNATURE_VERSION)
        signature_provided = bool(signature and signed_payload_string)

        if gate0_required and not signature_provided:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "SIGNATURE_REQUIRED",
                    "message": "App v2.0.0+ must provide hardware signature. Please update your app.",
                },
            )

        if signature_provided:
            from app.services.security.keystore_service import KeystoreService
            sig_valid = await KeystoreService.verify_scan_signature_from_string(
                roll_number=student_id,
                signed_payload_string=signed_payload_string,
                signature_hex=signature,
            )
            if not sig_valid:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"error_code": "SIG_INVALID", "message": "Hardware signature does not match enrolled key"},
                )

            fields_valid, reason = KeystoreService.validate_signed_payload_fields(
                signed_payload_string=signed_payload_string,
                session_id=session_id,
                roll_number=student_id,
                nonce=signature_nonce,
                gps_lat=gps_latitude,
                gps_lng=gps_longitude,
                monotonic_timestamp_ms=monotonic_timestamp_ms,
                platform=platform,
            )
            if not fields_valid:
                logger.warning(
                    "Gate 0 FIELD MISMATCH: student=%s reason=%s",
                    student_id, reason,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "SIG_INVALID", "message": f"Signed payload field mismatch: {reason}"},
                )

        # 1. Fetch Session and Secret
        active_session = await ActiveSessionsService.get_active_session(session_id)
        if not active_session or active_session.get("status") != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "SESSION_NOT_ACTIVE", "message": "The session is no longer active."},
            )

        session_secret = active_session.get("session_secret")
        if not session_secret:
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

        # 7. Hard GPS Veto — distance > geofence radius → immediate REJECT
        geo = active_session.get("geofence") or {}
        classroom_lat = geo.get("lat") or active_session.get("expected_latitude")
        classroom_lng = geo.get("lng") or active_session.get("expected_longitude")
        gps_radius = geo.get("radius_meters", 40)

        if gps_latitude is not None and gps_longitude is not None and classroom_lat is not None:
            dlat = math.radians(gps_latitude - float(classroom_lat))
            dlng = math.radians(gps_longitude - float(classroom_lng))
            a = (
                math.sin(dlat / 2) ** 2
                + math.cos(math.radians(float(classroom_lat)))
                * math.cos(math.radians(gps_latitude))
                * math.sin(dlng / 2) ** 2
            )
            distance = 6371000 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

            if distance > float(gps_radius):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "TRUST_REJECTED",
                        "message": f"You are {distance:.0f}m from the classroom (max {gps_radius}m). Move closer to the board.",
                        "trust_score": 0,
                        "flags": ["GPS_OUT_OF_BOUNDS"],
                    },
                )

        # 8. Monotonic Clock Verification — detect time tampering
        monotonic_soft_fail = False
        if monotonic_timestamp_ms is not None:
            effective_platform = platform or "android"
            effective_reboot_seq = reboot_seq if reboot_seq is not None else 1
            
            from app.services.system.monotonic_service import MonotonicService
            monotonic_result = await MonotonicService.verify(
                roll_number=student_id,
                monotonic_timestamp_ms=monotonic_timestamp_ms,
                reboot_seq=effective_reboot_seq,
                platform=effective_platform,
                ingress_time_ms=ingress_time_ms or int(time.time() * 1000),
                client_timestamp_ms=client_timestamp_ms or int(time.time() * 1000),
                was_offline=was_offline,
            )
            verdict = monotonic_result.get("verdict", "pass")
            if verdict == "hard_reject":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "MONOTONIC_DRIFT",
                        "message": "Clock drift detected. Sync your device time.",
                    },
                )
            if verdict == "soft_fail":
                monotonic_soft_fail = True
                logger.warning(
                    "Monotonic SOFT FAIL: student=%s drift=%.0fms tol=%.0fms — scan flagged",
                    student_id,
                    monotonic_result.get("drift_ms", 0),
                    monotonic_result.get("tolerance_ms", 0),
                )

        # 9. Trust Engine — GPS geofence + QR + Integrity + offline cap → trust score & verdict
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
            "latitude": classroom_lat,
            "longitude": classroom_lng,
        }

        integrity_verdict: dict[str, Any] | None = None
        if integrity_token and integrity_nonce:
            integrity_verdict = {
                "valid": not is_rooted,
                "is_rooted": is_rooted,
                "token": integrity_token,
                "nonce": integrity_nonce,
            }
        elif is_rooted:
            integrity_verdict = {
                "valid": False,
                "is_rooted": True,
                "device_integrity": False,
            }

        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=True,
            proximity_data=proximity_data,
            expected_context=expected_context,
            integrity_verdict=integrity_verdict,
            was_offline=was_offline,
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
                    "message": "Verification failed.",
                    "trust_score": trust_score,
                    "flags": flags,
                },
            )

        if verdict == "PENDING_AUDIT":
            attendance_status = "PENDING_AUDIT"
        else:
            attendance_status = "PRESENT" if verdict == "ACCEPT" else "SUSPICIOUS"

        # 8. Atomic Write to PostgreSQL
        attendance_payload = {
            "student_id": student_id,
            "studentName": student_name,
            "status": attendance_status,
            "timestamp": int(time.time() * 1000),
            "trust_score": trust_score,
            "grid_index": grid_index,
            "session_id": session_id,
            "verified_via": "smartboard_qr_v6.2",
            "device_fingerprint": device_fingerprint,
            "gps_latitude": gps_latitude,
            "gps_longitude": gps_longitude,
            "gps_accuracy": gps_accuracy,
            "biometric_verified": biometric_verified,
            "client_timestamp_ms": client_timestamp_ms or int(time.time() * 1000),
            "flags": flags,
            "faculty_id": active_session.get("faculty_id"),
            "gps_distance": trust_result.get("trust_gps_distance"),
        }

        # MIGRATION: Write to PostgreSQL instead of Firestore batch
        try:
            record_id = await attendance_repo.create_attendance_record_pg(
                session_id=session_id,
                student_id=student_id,
                status=attendance_status.lower() if attendance_status in ["PRESENT", "SUSPICIOUS", "PENDING_AUDIT"] else "pending_audit",
                confidence_score=float(trust_score) / 100.0,
                device_id=device_fingerprint,
                ip_address=None,
                user_agent=None,
            )
            
            if record_id:
                await attendance_repo.create_attendance_audit_pg(
                    attendance_record_id=record_id,
                    event_type="smartboard_scan",
                    evidence_data=attendance_payload,
                )
                logger.info(
                    "Smartboard attendance recorded: %s/%s (record_id=%s, trust=%d, verdict=%s)",
                    student_id,
                    session_id,
                    record_id,
                    trust_score,
                    attendance_status,
                )
        except Exception as e:
            logger.error(
                "Failed to write smartboard attendance to PostgreSQL for %s/%s: %s",
                student_id,
                session_id,
                e,
            )

        # Real-time UI notification via WebSocket (Zero-Cost)
        try:
            from app.services.system.broadcast_helper import (
                build_student_verified_payload,
                build_attendance_success_payload,
            )
            from app.services.system.websocket_manager import manager

            verified_payload = build_student_verified_payload(
                student_id=student_id,
                student_name=student_name or "",
                source="qr",
            )
            await manager.broadcast_to_attendance(session_id, verified_payload)

            success_payload = build_attendance_success_payload()
            await manager.broadcast_to_user(student_id, success_payload)
        except Exception as e:
            logger.warning("WebSocket broadcast failed in verify_attendance for %s: %s", student_id, e)

        # Write separate PendingAudit record for offline scans
        if attendance_status == "PENDING_AUDIT":
            try:
                pending_id = f"{student_id}_{session_id}"
                await db.collection("PendingAudit").document(pending_id).set({
                    "student_id": student_id,
                    "session_id": session_id,
                    "status": "PENDING_AUDIT",
                    "trust_score": trust_score,
                    "flags": flags,
                    "device_fingerprint": device_fingerprint,
                    "gps_latitude": gps_latitude,
                    "gps_longitude": gps_longitude,
                    "gps_accuracy": gps_accuracy,
                    "is_rooted": is_rooted,
                    "was_offline": True,
                    "verified_by": "reactive_v6.2",
                    "recorded_at": SERVER_TIMESTAMP,
                    "recorded_at_ms": int(time.time() * 1000),
                })
            except Exception as e:
                logger.error("Failed to write PendingAudit for %s/%s: %s", session_id, student_id, e)

        # 10. Counter Update & Auto-Termination (non-fatal — counter can lag, data is in audit)
        try:
            await ActiveSessionsService.increment_attendance_and_check_completion(session_id)
            try:
                from app.services.system.broadcast_helper import build_live_count_update_payload
                from app.services.system.websocket_manager import manager

                count_payload = await build_live_count_update_payload(session_id)
                await manager.broadcast_to_attendance(session_id, count_payload)
            except Exception as e:
                logger.warning("WebSocket count broadcast failed in verify_attendance for %s: %s", student_id, e)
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
