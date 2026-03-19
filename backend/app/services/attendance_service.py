"""
Unified Attendance Service - Core business logic for marking attendance.
Consolidates logic from attendance_submission.py and router-based pilots.
"""

import logging
from typing import Any

from fastapi import HTTPException, status

from app.repositories.attendance_repository import AttendanceRepository
from app.services.anomaly_detection_service import AnomalyDetectionService

logger = logging.getLogger(__name__)

class AttendanceService:
    """Handle attendance business logic using Repositories"""

    def __init__(self, attendance_repo: AttendanceRepository = None):
        self.attendance_repo = attendance_repo or AttendanceRepository()

    async def check_for_duplicates(self, student_id: str, session_id: str) -> None:
        """Check if student already marked attendance for this session"""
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
    ) -> dict[str, Any]:
        """Create attendance record using repository"""
        # Run Anomaly Detection (AI Heuristics)
        anomaly_flags = await AnomalyDetectionService.analyze_submission(
            student_id=student_id,
            session_id=session["id"],
            device_fid=device_fid,
            location_data=location_data or {},
        )

        trust_flags = trust_result.get("flags", [])
        if anomaly_flags:
            trust_flags.extend(anomaly_flags)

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
        scan_timestamp: int = None
    ):
        """Standard entry point for QR-based attendance"""
        from app.services.session_service import SessionService
        from app.services.trust_engine import TrustEngine
        from app.utils.totp_validator import TOTPValidator
        from app.services.token_validator import TokenValidator

        # 1. Fetch Session
        session_service = SessionService()
        session = await session_service.get_session_details(session_id)

        # 2. Check Duplicates
        await self.check_for_duplicates(student_id, session_id)

        # 3. QR Validation
        qr_valid = False
        session_secret = session.get("session_secret")
        
        if session_secret:
            # V3.0 TOTP Flow
            qr_valid = TOTPValidator.validate_token(
                secret=session_secret,
                token=qr_token,
                current_timestamp_ms=scan_timestamp # Use scan time for offline sync
            )
        else:
            # V1.0/V2.0 Legacy Flow
            token_result = TokenValidator.validate_qr_token(
                qr_token, 
                scan_timestamp=(scan_timestamp // 1000) if scan_timestamp else None
            )
            qr_valid = token_result.is_valid

        # 4. Basic Trust Evaluation
        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=location_data or {},
            expected_context={
                "room_id": session.get("classroom_id") or session.get("room_id"),
                "latitude": session.get("expected_latitude") or session.get("latitude"),
                "longitude": session.get("expected_longitude") or session.get("longitude"),
            }
        )

        # 5. Record
        return await self.record_attendance(
            student_id, 
            session, 
            trust_result, 
            location_data
        )

