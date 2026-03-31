"""
Unified Attendance Service - Core business logic for marking attendance.
Consolidates logic from attendance_submission.py and router-based pilots.
"""

import logging
from typing import Any

from fastapi import HTTPException, status

from opentelemetry import trace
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
        totp_validator: Any = None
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

    async def check_for_duplicates(self, student_id: str, session_id: str) -> None:
        """
        Check if student already marked attendance for this session.
        
        Args:
            student_id: The unique identifier for the student.
            session_id: The unique identifier for the attendance session.
            
        Raises:
            HTTPException: 409 Conflict if attendance already exists.
        """
        existing = await self.attendance_repo.get_student_attendance_for_session(student_id, session_id)

        if existing:
            logger.warning("Duplicate attendance attempt: student=%s, session=%s", student_id, session_id)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error_code": "DUPLICATE_ATTENDANCE", "message": "Attendance already marked"}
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
            "present" if (trust_result["status"] == "ACCEPT" and not anomaly_flags) else "suspicious"
        )

        attendance_data = {
            "student_id": student_id,
            "session_id": session["id"],
            "faculty_id": session.get("faculty_id"), # CRITICAL for Security Rules
            "status": attendance_status,
            "trust_score": trust_result["score"],
            "trust_qr_score": trust_result.get("trust_qr_score", 0),
            "trust_gps_score": trust_result.get("trust_gps_score", 0),
            "trust_wifi_score": trust_result.get("trust_wifi_score", 0),
            "trust_ble_score": trust_result.get("trust_ble_score", 0),
            "trust_gps_distance": trust_result.get("trust_gps_distance"),
            "trust_wifi_bssid": trust_result.get("trust_wifi_bssid"),
            "trust_ble_beacons_matched": trust_result.get("trust_ble_beacons_matched"),
            "trust_flags": trust_flags,
            "device_fid": device_fid,
            "location_validation_valid": trust_result.get("location_validation_valid"),
            "is_offline": is_offline,
            "integrity_valid": integrity_verdict.get("valid") if integrity_verdict else None,
            "integrity_verdict": integrity_verdict.get("verdict") if integrity_verdict else None,
        }

        if location_data:
            gps = location_data.get("gps", {})
            attendance_data.update({
                "location_gps_latitude": gps.get("latitude"),
                "location_gps_longitude": gps.get("longitude"),
                "location_gps_accuracy": gps.get("accuracy"),
                "location_wifi_bssid": location_data.get("wifi", {}).get("bssid"),
                "location_bluetooth_beacons": [b.get("uuid") for b in location_data.get("ble", []) if b.get("uuid")],
            })

        with tracer.start_as_current_span("db_create_attendance_record"):
            # 1. Persistent Audit (Historical Record)
            record_id = await self.attendance_repo.create_attendance_record(attendance_data)
            
            # 2. REACTIVE MAGIC SYNC (v3.1)
            # Update the ActiveSessions collection to trigger real-time UI updates on SmartBoard/Mobile
            from app.core.firebase import db as firestore_db, SERVER_TIMESTAMP as FS_TIMESTAMP
            
            session_id = session["id"]
            reactive_ref = firestore_db.collection("ActiveSessions").document(session_id).collection("attendees").document(student_id)
            
            # Lightweight reactive payload
            await reactive_ref.set({
                "student_id": student_id,
                "status": "PRESENT",
                "timestamp": FS_TIMESTAMP,
                "trust_score": trust_result["score"],
                "device_id": device_fid
            }, merge=True)

        return {
            "id": record_id,
            **attendance_data,
            "session_name": session.get("name", "Class"),
        }

    async def validate_fast_path(
        self,
        session_id: str,
        qr_token: str,
        scan_timestamp: int,
        ingress_timestamp: float | None = None
    ) -> dict[str, Any]:
        """
        Step 3: Math & Time Check (Instant Fail/Pass)
        Microsecond-speed validation using cached secrets and hardware-bound HMAC.
        """
        # 1. Fetch Secret from Cache (Phase 3: Redis-First)
        from app.services.token_validator import TokenValidator
        cache_data = await TokenValidator.get_session_secret_from_cache(session_id)
        
        if not cache_data:
            logger.warning(f"No secret found for session {session_id} - Potential hack or expired cache")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "SESSION_NOT_FOUND", "message": "The session secret has expired or is invalid."}
            )

        secret = cache_data["secret"]
        room_id = cache_data["room_id"]

        # 2. Cryptographic Verification (Phase 4: Math-First)
        # Compare against ingress_time (Fairness)
        result = TokenValidator.validate_qr_token(
            qr_payload=qr_token,
            scan_timestamp=(scan_timestamp // 1000) if scan_timestamp else None,
            secret_key=secret,
            ingress_timestamp=ingress_timestamp
        )

        if not result.is_valid:
            logger.warning(f"QR MATH FAILED: {result.error_message}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": result.error_code, "message": result.error_message}
            )

        # Result: If math passes, the data is 100% authentic (Phase 4.4)
        return {
            "session_id": session_id,
            "room_id": room_id,
            "secret": secret,
            "result": result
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
        integrity_verdict: dict[str, Any] | None = None,
    ):
        """
        Step 5: The Background Commit (The Illusion of Speed)
        Performs the heavy lifting: duplicate checks, profile verification, and record creation.
        """
        try:
            # 1. Verification Logic
            # (Note: Session is trusted from the HMAC fast-path)
            await self.check_for_duplicates(student_id, session_id)

            # 2. Trust Evaluation
            trust_result = await self.trust_engine.evaluate_trust(
                qr_valid=trust_qr_valid,
                proximity_data=location_data or {},
                expected_context={
                    "room_id": room_id,
                    "latitude": None, # Future: Fetch from cached session metadata
                    "longitude": None,
                },
                integrity_verdict=integrity_verdict
            )

            # 3. Final Persistence
            # Re-fetch session minimal dictionary (required for metadata mapping)
            session = await self.session_service.get_and_verify_session_for_attendance(session_id, is_offline=is_offline)
            
            await self.record_attendance(
                student_id=student_id,
                session=session,
                trust_result=trust_result,
                location_data=location_data,
                device_fid=device_fid,
                is_offline=is_offline,
                integrity_verdict=integrity_verdict
            )
            
            logger.info(f"Background Commit Successful: student={student_id} session={session_id}")
            
        except Exception as e:
            logger.error(f"BACKGROUND COMMIT FAILED: student={student_id} session={session_id} - Error: {e}")

    async def record_board_attendance(
        self,
        student_id: str,
        session_id: str,
        room_id: str,
        entry_type: str = "RFID",
        timestamp_ms: int = None
    ) -> dict[str, Any]:
        """
        Specialized entry point for Native SmartBoard (v5.2). 
        Bypasses QR/TOTP math-first checks as the board itself is a trusted hardware node.
        """
        # 1. Verify Session & Room Alignment (Zero-Trust)
        # We allow a slightly wider grace period for SmartBoard clocks
        session = await self.session_service.get_and_verify_session_for_attendance(
            session_id, timestamp_ms or int(datetime.utcnow().timestamp() * 1000), False
        )
        
        if session.get("classroom_id") != room_id:
            logger.error(f"🛑 ROOM MISMATCH: Board in {room_id} tried to mark attendance for session in {session.get('classroom_id')}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "ROOM_MISMATCH", "message": "This session is not scheduled for this room."}
            )

        # 2. Duplicate Check
        await self.check_for_duplicates(student_id, session_id)

        # 3. Simple Trust (Hardware Is Trusted)
        trust_result = {
            "status": "ACCEPT",
            "score": 100.0,
            "flags": [f"SMARTBOARD_{entry_type}", "HARDWARE_TRUSTED"],
            "trust_qr_score": 100.0,
            "location_validation_valid": True
        }

        # 4. Record & Sync (Using Micro-Batching Repo)
        return await self.record_attendance(
            student_id=student_id,
            session=session,
            trust_result=trust_result,
            device_fid=f"SB_{room_id}",
            is_offline=False
        )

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
        ingress_timestamp: float | None = None
    ) -> dict[str, Any]:
        """
        Unified entry point following the 5-step Silver Bullet workflow.
        """
        # FAST PATH (Phase 4.3)
        fast_check = await self.validate_fast_path(
            session_id=session_id,
            qr_token=qr_token,
            scan_timestamp=scan_timestamp,
            ingress_timestamp=ingress_timestamp
        )
        
        # RECORD (Synchronous for now to maintain API compatibility, 
        # but refactored internal logic will be called)
        session = await self.session_service.get_and_verify_session_for_attendance(
            session_id, scan_timestamp, is_offline
        )
        
        trust_result = await self.trust_engine.evaluate_trust(
            qr_valid=True, # Proved by fast_check
            proximity_data=location_data or {},
            expected_context={
                "room_id": fast_check["room_id"],
                "latitude": session.get("expected_latitude"),
                "longitude": session.get("expected_longitude"),
            },
            integrity_verdict=integrity_verdict
        )

        return await self.record_attendance(
            student_id=student_id,
            session=session,
            trust_result=trust_result,
            location_data=location_data,
            is_offline=is_offline,
            integrity_verdict=integrity_verdict,
            device_fid=device_id
        )


