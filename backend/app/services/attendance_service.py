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
            record_id = await self.attendance_repo.create_attendance_record(attendance_data)

        return {
            "id": record_id,
            **attendance_data,
            "session_name": session.get("name", "Class"),
        }

    async def mark_attendance(
        self,
        session_id: str,
        student_id: str,
        qr_token: str,
        location_data: Any = None,
        scan_timestamp: int = None,
        is_offline: bool = False,
        integrity_verdict: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        High-level entry point for marking attendance from a QR scan.
        
        Args:
            session_id: Target session ID.
            student_id: Student ID from JWT.
            qr_token: The token scanned from the SmartBoard.
            location_data: GPS/WiFi/BLE context.
            scan_timestamp: When the scan occurred (ms).
            is_offline: If this is a delayed sync.
            integrity_verdict: Result of Play Integrity check.
            
        Returns:
            The created attendance record summary.
        """
        # 1. Fetch & Verify Session
        session = await self.session_service.get_and_verify_session_for_attendance(
            session_id, scan_timestamp, is_offline
        )

        # 2. Check Duplicates
        await self.check_for_duplicates(student_id, session_id)

        # 3. QR Validation
        qr_valid = False
        session_secret = session.get("session_secret")

        if session_secret:
            # V3.0 TOTP Flow
            qr_valid = self.totp_validator.validate_token(
                secret=session_secret,
                token=qr_token,
                current_timestamp_ms=scan_timestamp
            )
        else:
            # V1.0/V2.0 Legacy Flow
            token_result = self.token_validator.validate_qr_token(
                qr_token,
                scan_timestamp=(scan_timestamp // 1000) if scan_timestamp else None,
                allow_offline=is_offline
            )
            qr_valid = token_result.is_valid

        # 4. Multi-Factor Trust Evaluation
        trust_result = await self.trust_engine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=location_data or {},
            expected_context={
                "room_id": session.get("classroom_id") or session.get("room_id"),
                "latitude": session.get("expected_latitude") or session.get("latitude"),
                "longitude": session.get("expected_longitude") or session.get("longitude"),
            },
            integrity_verdict=integrity_verdict
        )

        # 5. Record
        return await self.record_attendance(
            student_id=student_id,
            session=session,
            trust_result=trust_result,
            location_data=location_data,
            is_offline=is_offline,
            integrity_verdict=integrity_verdict
        )

