"""
Unified Attendance Service - Core business logic for marking attendance.
Consolidates logic from attendance_submission.py and router-based pilots.
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from opentelemetry import trace

from app.core.config import settings
from app.repositories.attendance_repository import AttendanceRepository
from app.services.security.anomaly_detection_service import AnomalyDetectionService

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
            from app.services.auth.session_service import SessionService

            self.session_service = SessionService()
        else:
            self.session_service = session_service

        if trust_engine is None:
            from app.services.security.trust_engine import TrustEngine

            self.trust_engine = TrustEngine
        else:
            self.trust_engine = trust_engine

        if token_validator is None:
            from app.services.auth.token_validator import TokenValidator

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

        Raises:
            HTTPException: 403 ACCOUNT_BLOCKED if the account is blocked.
        """

        from app.core.database import get_session
        from app.models.user import User
        from sqlalchemy import select

        async for session in get_session():
            stmt = select(User).where(User.id == student_id, User.is_active == False)
            result = await session.execute(stmt)
            blocked_user = result.scalar_one_or_none()
            break

        if blocked_user:
            logger.warning(
                "BLOCKED account attempted attendance: student=%s", student_id,
            )
            from app.core.errors import AttendanceErrorCode
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": AttendanceErrorCode.ACCOUNT_BLOCKED,
                    "message": "Your account has been suspended. Please contact administration.",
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
        t3_data: dict[str, Any] | None = None,
        student_email: str | None = None,
        student_name: str | None = None,
    ) -> dict[str, Any]:
        """
        Create attendance record in the database with v7.0 signals.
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
        # ----------------------------------------------------------------
        if anomaly_flags and firebase_uid:
            from app.services.security.suspicious_user_action_service import (
                SuspiciousUserActionService,
            )

            asyncio.create_task(
                SuspiciousUserActionService.enforce(
                    student_id=student_id,
                    uid=firebase_uid,
                    flags=anomaly_flags,
                    session_id=session["id"],
                    role="student",
                )
            )

        attendance_data = {
            "student_id": student_id,
            "session_id": session["id"],
            "faculty_id": session.get("faculty_id"),
            "status": attendance_status,
            "trust_score": trust_result["score"],
            "trust_qr_score": trust_result.get("trust_qr_score", 0),
            "trust_gps_score": trust_result.get("trust_gps_score", 0),
            "trust_pedometer_score": trust_result.get("trust_pedometer_score", 0),
            "trust_t3_score": trust_result.get("trust_t3_score", 0),
            "trust_flags": trust_flags,
            "device_fid": device_fid,
            "is_offline": is_offline,
            "marked_at": datetime.now(timezone.utc).isoformat(),
        }

        if t3_data:
            attendance_data.update({
                "t3_lat": t3_data.get("t3_lat"),
                "t3_lng": t3_data.get("t3_lng"),
                "t3_acc": t3_data.get("t3_acc"),
                "pedometer_delta": t3_data.get("pedometer_delta"),
                "anchor_step_count": t3_data.get("anchor_step_count"),
                "t3_timestamp_ms": t3_data.get("t3_timestamp_ms"),
                "shadow_trail": t3_data.get("shadow_trail"),
            })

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
            record_id = await self.attendance_repo.create_attendance_record(attendance_data)

            # WebSocket broadcast
            session_id = session["id"]
            section_id = session.get("section_id", "")
            try:
                from app.services.auth.active_sessions_service import ActiveSessionsService
                from app.services.system.broadcast_helper import (
                    build_attendance_success_payload,
                    build_live_count_update_payload,
                    build_student_verified_payload,
                )
                from app.services.system.websocket_manager import manager

                resolved_name = student_name or ""
                if not resolved_name:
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
                    source="qr",
                )
                await manager.broadcast_to_attendance(session_id, verified_payload)

                await ActiveSessionsService.increment_attendance_and_check_completion(session_id)
                count_payload = await build_live_count_update_payload(session_id)
                await manager.broadcast_to_attendance(session_id, count_payload)

                success_payload = build_attendance_success_payload()
                await manager.broadcast_to_user(student_id, success_payload)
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
        from app.services.auth.token_validator import TokenValidator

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
        
        from app.services.auth.active_sessions_service import ActiveSessionsService
        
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
        from app.services.auth.token_validator import ValidationResult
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
                "radius_meters": cache_data.get("radius_meters", 200),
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
            session_id, timestamp_ms or int(datetime.now(timezone.utc).timestamp() * 1000), False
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
        t3_data: dict[str, Any] | None = None,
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

        # RECORD
        session = await self.session_service.get_and_verify_session_for_attendance(
            session_id, scan_timestamp, is_offline
        )

        geo = session.get("geofence") or {}
        trust_result = await self.trust_engine.evaluate_trust(
            qr_valid=True,
            proximity_data=location_data or {},
            expected_context={
                "room_id": fast_check["room_id"],
                "latitude": geo.get("lat") or session.get("expected_latitude"),
                "longitude": geo.get("lng") or session.get("expected_longitude"),
            },
            integrity_verdict=integrity_verdict,
            was_offline=is_offline,
            t3_data=t3_data,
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
            t3_data=t3_data,
        )
