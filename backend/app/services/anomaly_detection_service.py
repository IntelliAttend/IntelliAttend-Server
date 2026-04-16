"""
AI Anomaly Detection Service
Heuristic and pattern-based detection of proxy attendance attempts
"""

import logging
from typing import Any

from google.cloud.firestore import FieldFilter
from opentelemetry import trace

from app.core.firebase import db
from app.repositories.attendance_repository import AttendanceRepository

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


class AnomalyDetectionService:
    """
    Detects suspicious attendance patterns using heuristics.
    In future phases, this can be expanded with real ML models.
    """

    @staticmethod
    async def analyze_submission(
        student_id: str, session_id: str, device_fid: str, location_data: dict[str, Any]
    ) -> list[str]:
        """
        Analyze a submission for anomalies

        Returns:
            List of detected anomaly flags
        """
        import asyncio

        flags = []

        # Execute checks in parallel
        with tracer.start_as_current_span("parallel_anomaly_checks"):
            tasks = [
                AnomalyDetectionService._check_shared_device(session_id, device_fid, student_id),
                AnomalyDetectionService._check_gps_cloning(session_id, location_data, student_id),
            ]

            results = await asyncio.gather(*tasks, return_exceptions=True)

        is_shared = results[0] if not isinstance(results[0], Exception) else False
        is_gps_duplicate = results[1] if not isinstance(results[1], Exception) else False

        # 1. Check for Shared Device
        if is_shared:
            flags.append("SHARED_DEVICE_DETECTION")
            logger.warning(
                "Anomaly: Device %s shared between students in session %s", device_fid, session_id
            )

        # 2. Check for GPS Identity
        if is_gps_duplicate:
            flags.append("GPS_CLONING_DETECTION")
            logger.warning("Anomaly: Identical GPS coordinates detected for student %s", student_id)

        return flags

    @staticmethod
    async def _check_shared_device(
        session_id: str, device_fid: str, current_student_id: str
    ) -> bool:
        """Check if this device ID has already been used for this session by another student"""
        if not device_fid:
            return False

        # Query attendance for this session with this device_fid
        attendance_repo = AttendanceRepository()
        others = await attendance_repo.find_many(
            filters={"session_id": session_id, "device_fid": device_fid}
        )

        # Filter out the current student (in case of retry)
        other_students = [a for a in others if a.get("student_id") != current_student_id]
        return len(other_students) > 0

    @staticmethod
    async def _check_gps_cloning(
        session_id: str, location_data: dict[str, Any], current_student_id: str
    ) -> bool:
        """Check if multiple students have EXACT same GPS coordinates (sign of script/spoofing)"""
        if not location_data or "gps" not in location_data:
            return False

        lat = location_data["gps"].get("latitude")
        lng = location_data["gps"].get("longitude")

        if lat is None or lng is None:
            return False

        # Find other attendance in same session with exact same coords
        # Note: In production, use a small epsilon or geohash
        query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("session_id", "==", session_id))
            .where(filter=FieldFilter("location_gps_latitude", "==", lat))
            .where(filter=FieldFilter("location_gps_longitude", "==", lng))
            .limit(5)
        )

        docs = []
        async for doc in query.stream():
            if doc.get("student_id") != current_student_id:
                docs.append(doc)

        return len(docs) > 0
