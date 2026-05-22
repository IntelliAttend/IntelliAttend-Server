"""
Unified Attendance Service - Core business logic for marking attendance.
Consolidates logic from attendance_submission.py and router-based pilots.
"""

import asyncio
import logging
from typing import Any

from fastapi import HTTPException, status
from opentelemetry import trace

from app.core.config import settings
from app.repositories.attendance_repository import AttendanceRepository
from app.services.anomaly_detection_service import AnomalyDetectionService

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


class AttendanceService:
    """
    Handle attendance business logic using Repositories and injected services.

    This service orchestrates the attendance marking process by validating
    sessions, tokens, and computing trust scores.
    """

    def __init__(
        self,
        attendance_repo: AttendanceRepository = None,
        session_service: Any = None,
        trust_engine: Any = None,
        token_validator: Any = None,
        totp_validator: Any = None,
    ):
        """
        Initialize with dependencies. Using Any for services to avoid circular imports
        at module level while allowing standard dependency injection.
        """
        self.attendance_repo = attendance_repo or AttendanceRepository()

        # Lazy imports for services to prevent circular dependencies while keeping DI
        if session_service is None:
            from app.services.session_service import SessionService

            self.session_service = SessionService()
        else:
            self.session_service = session_service

        if trust_engine is None:
            from app.services.trust_engine import TrustEngine

            self.trust_engine = TrustEngine
        else:
            self.trust_engine = trust_engine

        if token_validator is None:
            from app.services.token_validator import TokenValidator

            self.token_validator = TokenValidator
        else:
            self.token_validator = token_validator

        if totp_validator is None:
            from app.utils.totp_validator import TOTPValidator

            self.totp_validator = TOTPValidator
        else:
            self.totp_validator = totp_validator

    async def check_account_status(self, student_id: str) -> None:
        """
        Verify the student's account is active and not BLOCKED.

        A student can be BLOCKED by:
        - Admin manually setting status via the Dashboard.
        - The Automated Action Engine (SuspiciousUserActionService) after
          detecting HIGH/CRITICAL anomaly flags (e.g. SHARED_DEVICE_DETECTION).

        This is a Firestore point-read (O(1), ~10ms) that acts as an absolute
        security gate. It runs before the fast-path QR crypto so blocked students
        never receive a success response.

        Args:
            student_id: The student's application-level ID (roll number / email).

        Raises:
            HTTPException: 403 ACCOUNT_BLOCKED if the account is blocked.
        """
        from app.core.firebase import db

        user_doc = await db.collection("users").document(student_id).get()

        if user_doc.exists:
            user_data = user_doc.to_dict()
            unified = user_data.get("account_status") or user_data.get("status")
            if unified == "BLOCKED":
                blocked_reason = user_data.get(
                    "blocked_reason", "Account suspended by administrator."
                )
                logger.warning(
                    "BLOCKED account attempted attendance: student=%s reason=%s",
                    student_id,
                    blocked_reason,
                )
                from app.core.errors import AttendanceErrorCode
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": AttendanceErrorCode.ACCOUNT_BLOCKED,
                        "message": "Your account has been suspended. Please contact administration.",
                        "reason": blocked_reason,
                    },
                )

    async def check_for_duplicates(self, student_id: str, session_id: str) -> None:
        """
        Check if student already marked attendance for this session.

        Args:
            student_id: The unique identifier for the student.
            session_id: The unique identifier for the attendance session.

        Raises:
            HTTPException: 409 Conflict if attendance already exists.
        """
        existing = await self.attendance_repo.get_student_attendance_for_session(
            student_id, session_id
        )

        if existing:
            logger.warning(
                "Duplicate attendance attempt: student=%s, session=%s", student_id, session_id
            )
            from app.core.errors import AttendanceErrorCode
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error_code": AttendanceErrorCode.DUPLICATE_ATTENDANCE,
                    "message": "Attendance already marked",
                },
            )

    async def record_attendance(
        self,
        student_id: str,
        session: dict[str, Any],
        trust_result: dict[str, Any],
        location_data: dict[str, Any] = None,
        device_fid: str = None,
        is_offline: bool = False,
        integrity_verdict: dict[str, Any] | None = None,
        firebase_uid: str | None = None,
    ) -> dict[str, Any]:
        """
        Create attendance record in the database.

        Args:
            student_id: Unique student identifier.
            session: Session metadata dictionary.
            trust_result: Result from TrustEngine evaluation.
            location_data: raw sensor data (GPS, Wi-Fi, BLE).
            device_fid: Device hardware fingerprint.
            is_offline: Whether this is an offline sync event.
            integrity_verdict: Play Integrity validation result.

        Returns:
            The created attendance record with generated ID.
        """
        # Run Anomaly Detection (AI Heuristics)
        with tracer.start_as_current_span("anomaly_detection_analysis"):
            anomaly_flags = await AnomalyDetectionService.analyze_submission(
                student_id=student_id,
                session_id=session["id"],
                device_fid=device_fid,
                location_data=location_data or {},
            )

        trust_flags = trust_result.get("flags", [])
        if anomaly_flags:
            trust_flags.extend(anomaly_flags)

        if is_offline:
            trust_flags.append("OFFLINE_SYNC")

        attendance_status = (
            "present"
            if (trust_result["status"] == "ACCEPT" and not anomaly_flags)
            else "suspicious"
        )

        # ----------------------------------------------------------------
        # Automated Action Engine — converts flags into enforcement
        # Runs in the background so it never adds latency to the response.
        # Requires firebase_uid to set the user-level Redis kill switch.
        # ----------------------------------------------------------------
        if anomaly_flags and firebase_uid:
            from app.services.suspicious_user_action_service import SuspiciousUserActionService

            asyncio.create_task(
                SuspiciousUserActionService.enforce(
                    student_id=student_id,
                    uid=firebase_uid,
                    flags=anomaly_flags,
                    session_id=session["id"],
                    role="student",
                )
            )
        elif anomaly_flags and not firebase_uid:
            logger.warning(
                "Action Engine skipped for student=%s: firebase_uid not provided. "
                "Pass firebase_uid to record_attendance() to enable automated enforcement.",
                student_id,
            )

        attendance_data = {
            "student_id": student_id,
            "session_id": session["id"],
            "faculty_id": session.get("faculty_id"),  # CRITICAL for Security Rules
            "status": attendance_status,
            "trust_score": trust_result["score"],
            "trust_qr_score": trust_result.get("trust_qr_score", 0),
            "trust_gps_score": trust_result.get("trust_gps_score", 0),
            "trust_gps_distance": trust_result.get("trust_gps_distance"),
            "trust_flags": trust_flags,
            "device_fid": device_fid,
            "location_validation_valid": trust_result.get("location_validation_valid"),
            "is_offline": is_offline,
            "integrity_valid": integrity_verdict.get("valid") if integrity_verdict else None,
            "integrity_verdict": integrity_verdict.get("verdict") if integrity_verdict else None,
        }

        if location_data:
            gps = location_data.get("gps", {})
            attendance_data.update(
                {
                    "location_gps_latitude": gps.get("latitude"),
                    "location_gps_longitude": gps.get("longitude"),
                    "location_gps_accuracy": gps.get("accuracy"),
                }
            )

        with tracer.start_as_current_span("db_create_attendance_record"):
            # 1. Persistent Audit (Historical Record)
            record_id = await self.attendance_repo.create_attendance_record(attendance_data)

            # 2. REACTIVE UI NOTIFICATION VIA WEBSOCKET (Zero-Cost, P0)
            # REMOVED ActiveSessions/{id}/attendees subcollection write for cost optimization.
            # Using WebSocket broadcast instead to update SmartBoard/Mobile in real-time.
            session_id = session["id"]
            try:
                from app.services.websocket_manager import manager
                from datetime import UTC, datetime
                await manager.broadcast_to_room(
                    room_id=f"session_{session_id}",
                    message={
                        "type": "ATTENDANCE_MARKED",
                        "student_id": student_id,
                        "status": attendance_status,
                        "trust_score": trust_result["score"],
                        "recorded_at": datetime.now(UTC).isoformat(),
                    }
                )
            except Exception as e:
                logger.warning("WebSocket broadcast failed for scan %s: %s", student_id, e)

        return {
            "id": record_id,
            **attendance_data,
            "session_name": session.get("name", "Class"),
        }

    async def validate_fast_path(
        self,
        session_id: str,
        qr_payload: str,
        qr_signature: str,
        scan_timestamp: int,
        ingress_timestamp: float | None = None,
    ) -> dict[str, Any]:
        """
        Step 3: Math & Time Check (Instant Fail/Pass)
        Microsecond-speed validation using cached secrets and hardware-bound HMAC.
        """
        # 1. Fetch Secret from Cache (Phase 3: Redis-First)
        from app.services.token_validator import TokenValidator

        cache_data = await TokenValidator.get_session_secret_from_cache(session_id)

        if not cache_data:
            logger.warning(
                f"No secret found for session {session_id} - Potential hack or expired cache"
            )
            from app.core.errors import AttendanceErrorCode
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error_code": AttendanceErrorCode.SESSION_NOT_FOUND,
                    "message": "The session secret has expired or is invalid.",
                },
            )

        secret = cache_data["secret"]
        room_id = cache_data["room_id"]

        # 2. Protocol-Aware Verification (Golden Contract Aligned)
        # Reconstruct full token string for internal validator or validate directly
        full_token = f"IATT::{qr_payload}::{qr_signature}"
        
        from app.services.active_sessions_service import ActiveSessionsService
        
        qr_valid, error_msg, active_data = await ActiveSessionsService.validate_token_against_session(
            token=full_token, session_id=session_id
        )

        if not qr_valid:
            logger.warning(f"QR VALIDATION FAILED: {error_msg}")
            from app.core.errors import AttendanceErrorCode
            
            # Map error messages to Enums
            error_code = AttendanceErrorCode.INVALID_QR
            if "expired" in (error_msg or "").lower():
                error_code = AttendanceErrorCode.TOKEN_EXPIRED
            elif "signature" in (error_msg or "").lower():
                error_code = AttendanceErrorCode.INVALID_SIGNATURE
                
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": error_code, "message": error_msg or "Invalid QR code"},
            )

        # Build a synthetic ValidationResult for compatibility with background commit
        from app.services.token_validator import ValidationResult
        result = ValidationResult(is_valid=True, details={"session_id": session_id})

        # Result: If math passes, the data is 100% authentic (Phase 4.4)
        # Return the full cached session context so the background commit
        # has real coordinates — never hardcoded None values.
        return {
            "session_id": session_id,
            "room_id": room_id,
            "secret": secret,
            "result": result,
            # Live classroom location context (sourced from Firestore via Redis)
            "session_coords": {
                "latitude": cache_data.get("latitude"),
                "longitude": cache_data.get("longitude"),
                "radius_meters": cache_data.get("radius_meters", 50),
                "campus_id": cache_data.get("campus_id"),
                "block_id": cache_data.get("block_id"),
                "floor_id": cache_data.get("floor_id"),
            },
        }

    async def finalize_attendance_workflow(
        self,
        student_id: str,
        session_id: str,
        room_id: str,
        trust_qr_valid: bool,
        location_data: dict[str, Any],
        device_fid: str,
        is_offline: bool,
        scan_timestamp_ms: int = 0,
        session_coords: dict[str, Any] | None = None,
        integrity_verdict: dict[str, Any] | None = None,
        firebase_uid: str | None = None,
    ):
        """
        The Background Commit — guaranteed persistence path.

        This method is the single point of truth for writing attendance to the DB.
        It deliberately re-validates critical conditions that could have changed
        between the instant 200 OK was returned and now (TOCTOU window ~50ms-5s).

        Parameters
        ----------
        scan_timestamp_ms : int
            Original scan timestamp in milliseconds from the student's submission.
            Used to enforce the offline sync window at commit time.
        session_coords : dict | None
            Live classroom coordinates fetched from Redis at fast-path time.
            Contains lat, lng, radius_meters, campus_id, block_id, floor_id.
            Never None in production; guards against the GPS score becoming 0
            due to missing location context.
        """
        import time as _time

        try:
            # ── TOCTOU GUARD 1: Re-check account status at commit time ─────────
            # The controller checked status at request time (~50ms–5s ago).
            # If a block was applied in that window (by admin or Action Engine),
            # we must NOT write the attendance record.
            try:
                await self.check_account_status(student_id)
            except HTTPException as blocked_exc:
                logger.warning(
                    "COMMIT ABORTED: student=%s was BLOCKED between 200 OK and commit. " "error=%s",
                    student_id,
                    blocked_exc.detail,
                )
                return  # Silent drop — student already received 200 OK at scan time

            # ── TOCTOU GUARD 2: Elapsed-time sanity check ─────────────────────
            # Validate that the original scan timestamp is still within the
            # maximum allowed offline sync window. Protects against stale
            # replays if the commit queue backed up significantly.
            if scan_timestamp_ms:
                elapsed_seconds = _time.time() - (scan_timestamp_ms / 1000)
                max_allowed = settings.QR_MAX_OFFLINE_DELAY_SECONDS  # default 3600s (1 hour)
                if elapsed_seconds > max_allowed:
                    logger.error(
                        "COMMIT REJECTED: stale scan for student=%s session=%s "
                        "elapsed=%.1fs max_allowed=%ss",
                        student_id,
                        session_id,
                        elapsed_seconds,
                        max_allowed,
                    )
                    return  # Don't silently write stale data

            # ── STEP 1: Duplicate guard ────────────────────────────────────────
            await self.check_for_duplicates(student_id, session_id)

            # ── STEP 2: Trust Evaluation ───────────────────────────────────────
            # Use real classroom coordinates from the Redis-cached session context.
            # Falls back to None only when classroom has no stored coordinates
            # (e.g., unregistered room), never due to hardcoding.
            coords = session_coords or {}
            trust_result = await self.trust_engine.evaluate_trust(
                qr_valid=trust_qr_valid,
                proximity_data=location_data or {},
                expected_context={
                    "room_id": room_id,
                    "latitude": coords.get("latitude"),
                    "longitude": coords.get("longitude"),
                    "radius_meters": coords.get("radius_meters", 50),
                    "campus_id": coords.get("campus_id"),
                    "block_id": coords.get("block_id"),
                    "floor_id": coords.get("floor_id"),
                },
                integrity_verdict=integrity_verdict,
            )

            # ── STEP 3: Re-fetch session for metadata ──────────────────────────
            session = await self.session_service.get_and_verify_session_for_attendance(
                session_id,
                scan_timestamp_ms=scan_timestamp_ms,
                is_offline=is_offline,
            )

            # ── STEP 4: Persist ────────────────────────────────────────────────
            await self.record_attendance(
                student_id=student_id,
                session=session,
                trust_result=trust_result,
                location_data=location_data,
                device_fid=device_fid,
                is_offline=is_offline,
                integrity_verdict=integrity_verdict,
                firebase_uid=firebase_uid,
            )

            logger.info(
                "✅ Background Commit Successful: student=%s session=%s trust=%s",
                student_id,
                session_id,
                trust_result.get("status"),
            )

        except HTTPException:
            # Re-raise HTTPExceptions so the commit queue can distinguish
            # permanent failures (4xx) from transient ones (5xx / network).
            raise
        except Exception as e:
            logger.error(
                "❌ BACKGROUND COMMIT FAILED: student=%s session=%s error=%s",
                student_id,
                session_id,
                e,
            )
            raise  # Re-raise so commit queue can retry

    async def record_board_attendance(
        self,
        student_id: str,
        session_id: str,
        room_id: str,
        entry_type: str = "RFID",
        timestamp_ms: int = None,
    ) -> dict[str, Any]:
        """
        Specialized entry point for Native SmartBoard (v5.2).
        Bypasses QR/TOTP math-first checks as the board itself is a trusted hardware node.

        v5.4 Change: Instead of writing through record_attendance() synchronously
        (which does 2 Firestore reads + 1 write per scan), we push a validated
        payload to the board_attendance_queue Redis list. The BoardAttendanceWorker
        background loop drains the queue asynchronously.

        This eliminates ALL Firestore writes from the board scan hot path.
        """
        import json as _json
        import time as _time

        # 1. Verify Session & Room Alignment (Zero-Trust)
        # We allow a slightly wider grace period for SmartBoard clocks
        session = await self.session_service.get_and_verify_session_for_attendance(
            session_id, timestamp_ms or int(datetime.utcnow().timestamp() * 1000), False
        )

        if session.get("classroom_id") != room_id:
            logger.error(
                f"🛑 ROOM MISMATCH: Board in {room_id} tried to mark attendance for session in {session.get('classroom_id')}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "ROOM_MISMATCH",
                    "message": "This session is not scheduled for this room.",
                },
            )

        # 2. Duplicate Check
        await self.check_for_duplicates(student_id, session_id)

        # 3. Simple Trust (Hardware Is Trusted)
        trust_result = {
            "status": "ACCEPT",
            "score": 100.0,
            "flags": [f"SMARTBOARD_{entry_type}", "HARDWARE_TRUSTED"],
            "trust_qr_score": 100.0,
            "location_validation_valid": True,
        }

        # 4. Push to Redis queue — no Firestore write in the hot path
        payload = {
            "student_id": student_id,
            "session": session,
            "trust_result": trust_result,
            "location_data": None,
            "device_fid": f"SB_{room_id}",
            "is_offline": False,
            "enqueued_at": _time.time(),
            "retry_count": 0,
        }

        from app.core.redis import get_redis

        redis = await get_redis()
        if redis:
            await redis.rpush(
                "board_attendance_queue",
                _json.dumps(payload, default=str),
            )
        else:
            logger.warning(
                "Redis unavailable — executing board attendance inline for %s",
                student_id,
            )
            asyncio.create_task(self.record_attendance(**{
                k: v for k, v in payload.items()
                if k in ("student_id", "session", "trust_result", "location_data", "device_fid", "is_offline")
            }))

        return {
            "student_id": student_id,
            "session_id": session_id,
            "status": "queued",
        }

    async def mark_attendance(
        self,
        session_id: str,
        student_id: str,
        qr_token: str,
        location_data: Any = None,
        device_id: str = None,
        scan_timestamp: int = None,
        is_offline: bool = False,
        integrity_verdict: dict[str, Any] | None = None,
        ingress_timestamp: float | None = None,
        firebase_uid: str | None = None,
    ) -> dict[str, Any]:
        """
        Unified entry point following the 5-step Silver Bullet workflow.
        """
        # FAST PATH (Phase 4.3)
        parts = qr_token.strip().split("::")
        if len(parts) != 3:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error_code": "INVALID_TOKEN_FORMAT", "message": "Expected IATT::<payload>::<signature>"},
            )
        _, qr_payload, qr_signature = parts
        fast_check = await self.validate_fast_path(
            session_id=session_id,
            qr_payload=qr_payload,
            qr_signature=qr_signature,
            scan_timestamp=scan_timestamp,
            ingress_timestamp=ingress_timestamp,
        )

        # RECORD (Synchronous for now to maintain API compatibility,
        # but refactored internal logic will be called)
        session = await self.session_service.get_and_verify_session_for_attendance(
            session_id, scan_timestamp, is_offline
        )

        geo = session.get("geofence") or {}
        trust_result = await self.trust_engine.evaluate_trust(
            qr_valid=True,  # Proved by fast_check
            proximity_data=location_data or {},
            expected_context={
                "room_id": fast_check["room_id"],
                "latitude": geo.get("lat") or session.get("expected_latitude"),
                "longitude": geo.get("lng") or session.get("expected_longitude"),
            },
            integrity_verdict=integrity_verdict,
        )

        return await self.record_attendance(
            student_id=student_id,
            session=session,
            trust_result=trust_result,
            location_data=location_data,
            is_offline=is_offline,
            integrity_verdict=integrity_verdict,
            device_fid=device_id,
            firebase_uid=firebase_uid,
        )
