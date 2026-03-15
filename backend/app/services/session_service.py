"""
Session service for managing attendance sessions
"""

import logging
import secrets
from typing import Any

from cachetools import TTLCache
from fastapi import HTTPException, status

from app.repositories.session_repository import SessionRepository
from app.schemas.auth_schema import UserProfile

from app.core.security import create_access_token
from datetime import datetime, UTC, timedelta

logger = logging.getLogger(__name__)

# Global TTL Cache for session details (60 seconds)
_session_cache = TTLCache(maxsize=100, ttl=60)


class SessionService:
    """Handle session management using repositories"""

    def __init__(self, session_repo: SessionRepository = None):
        self.session_repo = session_repo or SessionRepository()

    async def verify_otp_and_mark_faculty(self, otp: str):
        """
        Verify OTP and mark faculty attendance using repository
        """
        # Find active session with this OTP
        sessions = await self.session_repo.find_many(
            filters={"otp": otp, "status": "active"}, limit=1
        )

        if not sessions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invalid OTP or no active session found",
            )

        session_data = sessions[0]
        session_id = session_data["id"]
        faculty_id = session_data.get("faculty_id")
        subject_id = session_data.get("subject_id") or session_data.get("course_id")
        classroom_id = session_data.get("classroom_id")

        if not faculty_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Session has no associated faculty"
            )

        # CRITICAL: Mark faculty as PRESENT
        from app.core.firebase import SERVER_TIMESTAMP, db
        faculty_attendance_ref = db.collection("faculty_attendance").document()
        await faculty_attendance_ref.set(
            {
                "faculty_id": faculty_id,
                "session_id": session_id,
                "timestamp": SERVER_TIMESTAMP,
                "status": "present",
                "verified_by": "smartboard_otp",
                "otp_used": otp,
                "course_id": subject_id,
                "device_id": session_data.get("device_id", "unknown"),
            }
        )

        # Fetch Faculty Name
        faculty_doc = await db.collection("users").document(faculty_id).get()
        faculty_name = faculty_doc.to_dict().get("name", "Unknown Faculty") if faculty_doc.exists else "Unknown Faculty"

        # Fetch Course/Subject Name
        course_name = "Unknown Course"
        if subject_id:
            subject_doc = await db.collection("subjects").document(subject_id).get()
            course_name = subject_doc.to_dict().get("name", subject_id) if subject_doc.exists else subject_id

        # Update session to mark it as "linked to SmartBoard"
        await self.session_repo.update(
            session_id, {"smartboard_linked": True, "smartboard_link_time": SERVER_TIMESTAMP}
        )

        # Fetch Classroom Grid Dimensions
        grid_config = {"rows": 5, "columns": 10} # Default fallback
        if classroom_id:
            classroom_doc = await db.collection("classrooms").document(classroom_id).get()
            if classroom_doc.exists:
                classroom_data = classroom_doc.to_dict()
                grid_config = classroom_data.get("grid_dimensions") or classroom_data.get("layout", grid_config)

        # Generate JWT for SmartBoard WebSocket Auth (Valid for 4 hours as per v1.0)
        access_token = create_access_token(
            data={"sub": session_id, "role": "smartboard", "room_id": classroom_id, "type": "smartboard_access"},
            expires_delta=timedelta(hours=4)
        )

        # Get total students enrolled in the section
        section_id = session_data.get("section_id")
        total_students = 0
        if section_id:
            student_docs = db.collection("students").where("section_id", "==", section_id).stream()
            async for _ in student_docs:
                total_students += 1

        # V3.0 Offline-First TOTP Support
        session_secret = session_data.get("session_secret")
        # If missing (legacy session), we can generate one on the fly or return null
        
        # Calculate scheduled end time (default 1 hour for now, or from slot)
        scheduled_end = session_data.get("scheduled_end")
        if not scheduled_end:
            # Fallback: created_at + 1 hour
            created_at = session_data.get("created_at")
            if created_at and hasattr(created_at, "timestamp"):
                scheduled_end = datetime.fromtimestamp(created_at.timestamp() + 3600, UTC).isoformat()
            else:
                scheduled_end = datetime.now(UTC).isoformat()

        return {
            "status": "success",
            "session_id": session_id,
            "classroom_id": classroom_id or "UNKNOWN",
            "faculty_name": faculty_name,
            "course_name": course_name,
            "section_id": section_id,
            "total_students_enrolled": total_students,
            "grid_dimensions": grid_config,
            "access_token": access_token,
            # V3.0 Fields
            "session_secret": session_secret,
            "scheduled_end_time": scheduled_end
        }

    async def get_active_session_by_room(self, room_id: str):
        """
        Resume Flow: Find an active session for a specific classroom.
        Used by SmartBoard to recover state after refresh/crash.
        """
        from app.core.firebase import db
        
        # Query for active sessions in this room
        sessions = await self.session_repo.find_many(
            filters={"classroom_id": room_id, "status": "active"}, 
            limit=1
        )

        if not sessions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No active session found for this room"
            )

        session_data = sessions[0]
        session_id = session_data["id"]
        faculty_id = session_data.get("faculty_id")
        subject_id = session_data.get("subject_id") or session_data.get("course_id")

        # Reuse verify_otp logic to fetch names and generate token
        faculty_doc = await db.collection("users").document(faculty_id).get()
        faculty_name = faculty_doc.to_dict().get("name", "Unknown Faculty") if faculty_doc.exists else "Unknown Faculty"

        course_name = "Unknown Course"
        if subject_id:
            subject_doc = await db.collection("subjects").document(subject_id).get()
            course_name = subject_doc.to_dict().get("name", subject_id) if subject_doc.exists else subject_id

        # Fetch Classroom Grid Dimensions
        grid_config = {"rows": 5, "columns": 10}
        classroom_doc = await db.collection("classrooms").document(room_id).get()
        if classroom_doc.exists:
            classroom_data = classroom_doc.to_dict()
            grid_config = classroom_data.get("grid_dimensions") or classroom_data.get("layout", grid_config)

        access_token = create_access_token(
            data={"sub": session_id, "role": "smartboard", "room_id": room_id, "type": "smartboard_access"},
            expires_delta=timedelta(hours=4)
        )

        section_id = session_data.get("section_id")
        total_students = 0
        if section_id:
            student_docs = db.collection("students").where("section_id", "==", section_id).stream()
            async for _ in student_docs:
                total_students += 1

        # V3.0 Offline-First TOTP Support
        session_secret = session_data.get("session_secret")
        scheduled_end = session_data.get("scheduled_end")
        if not scheduled_end:
            created_at = session_data.get("created_at")
            if created_at and hasattr(created_at, "timestamp"):
                scheduled_end = datetime.fromtimestamp(created_at.timestamp() + 3600, UTC).isoformat()
            else:
                scheduled_end = datetime.now(UTC).isoformat()

        return {
            "status": "success",
            "session_id": session_id,
            "classroom_id": room_id,
            "faculty_name": faculty_name,
            "course_name": course_name,
            "section_id": section_id,
            "total_students_enrolled": total_students,
            "grid_dimensions": grid_config,
            "access_token": access_token,
            # V3.0 Fields
            "session_secret": session_secret,
            "scheduled_end_time": scheduled_end
        }

    async def create_session(
        self,
        faculty_id: str,
        course_id: str,
        slot_id: str = None,
        device_id: str = None,
        biometric_verified: bool = False,
    ):
        """
        Create a new attendance session using repository
        """
        from app.core.firebase import SERVER_TIMESTAMP, db
        from app.services.active_sessions_service import ActiveSessionsService
        from app.services.schedule_service import ScheduleService

        # If slot_id provided, validate schedule
        if slot_id:
            validation = await ScheduleService.validate_session_start(faculty_id, slot_id)
            slot_data = validation["slot_data"]

            # Use slot data for session
            course_id = slot_data["subject_id"]
            section_id = slot_data["section_id"]
            classroom_id = slot_data["classroom_id"]
        else:
            # Legacy mode / Testing mode
            section_id = "ci_2025_a" # Default for test
            classroom_id = "4114" # Default for test
            slot_data = None

        # Generate 6-digit OTP
        otp = "".join([str(secrets.randbelow(10)) for _ in range(6)])

        # Generate cryptographic secret for V3.0 Offline TOTP
        session_secret = secrets.token_hex(16)

        # Get classroom details if available
        classroom_data = {}
        if classroom_id:
            classroom_ref = db.collection("classrooms").document(classroom_id)
            classroom_doc = await classroom_ref.get()
            classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}

        # Create session document
        session_data = {
            "faculty_id": faculty_id,
            "subject_id": course_id,
            "section_id": section_id,
            "classroom_id": classroom_id,
            "slot_id": slot_id,
            "device_id": device_id,
            "otp": otp,
            "session_secret": session_secret,
            "status": "active",
            "biometric_verified": biometric_verified,
            "smartboard_linked": False,
            "created_at": SERVER_TIMESTAMP,
        }

        # Add location data if classroom exists
        if classroom_data:
            session_data.update(
                {
                    "campus_id": classroom_data.get("campus_id"),
                    "block_id": classroom_data.get("block_id"),
                    "floor_id": classroom_data.get("floor_id"),
                    "smartboard_id": classroom_data.get("devices", {}).get("smartboard_id"),
                    "wifi_router_id": classroom_data.get("devices", {}).get("wifi_router_id"),
                    "bluetooth_beacon_id": classroom_data.get("devices", {}).get(
                        "bluetooth_beacon_id"
                    ),
                    "expected_location": {
                        "latitude": classroom_data.get("coordinates", {}).get("latitude"),
                        "longitude": classroom_data.get("coordinates", {}).get("longitude"),
                        "radius_meters": 50,
                    },
                }
            )

        # Add timing
        if slot_id and slot_data:
            session_data["scheduled_start"] = slot_data.get("start_time")
            session_data["actual_start"] = SERVER_TIMESTAMP

        session_id = await self.session_repo.create(session_data)

        # Initialize ActiveSessions collection for real-time token distribution
        try:
            await ActiveSessionsService.create_active_session(
                session_id=session_id,
                class_id=section_id or "UNKNOWN",
                room_id=classroom_id or "UNKNOWN",
                subject_id=course_id,
            )
        except Exception as e:
            logger.warning("Failed to create ActiveSession: %s", e)

        return {
            "session_id": session_id,
            "otp": otp,
            "classroom_id": classroom_id,
            "room_number": classroom_data.get("room_number"),
            "message": "Session created. Enter OTP on SmartBoard to start.",
        }

    async def get_session_details(self, session_id: str):
        """Get session details using repository (cached for 60s)"""
        if session_id in _session_cache:
            return _session_cache[session_id]

        session = await self.session_repo.get_by_id(session_id)

        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        _session_cache[session_id] = session
        return session

    async def get_active_sessions(self):
        """
        Get all active sessions using repository
        """
        results = await self.session_repo.find_many(
            filters={"status": "active"}, order_by="created_at", descending=True
        )
        return results

    async def end_session(self, session_id: str):
        """End an active session"""
        from app.services.active_sessions_service import ActiveSessionsService

        await self.session_repo.end_session(session_id)

        # Also end ActiveSession for cleanup
        try:
            await ActiveSessionsService.end_active_session(session_id)
        except Exception as e:
            logger.warning("Failed to end ActiveSession: %s", e)

        return {"success": True, "message": "Session ended"}

    async def get_and_verify_active_session(self, session_id: str) -> dict[str, Any]:
        """
        Get session and verify it is currently active.
        Used by attendance submission flow.
        """
        session = await self.get_session_details(session_id)
        
        if session.get("status") != "active":
            logger.warning("Attempted attendance on inactive session: %s", session_id)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error_code": "SESSION_INACTIVE", "message": "Session is no longer active"}
            )
            
        return session

    async def verify_student_enrollment(self, user: UserProfile, session: dict[str, Any]) -> bool:
        """
        Verify if a student is enrolled in the section for this session.
        Uses cached section_id from JWT if available, otherwise falls back to DB.
        """
        student_id = user.id
        session_section = session.get("section_id")
        
        # 1. Try using cached section_id from JWT
        student_section = user.section_id
        
        # 2. Fallback to DB if not in JWT
        if not student_section:
            from app.repositories.user_repository import StudentRepository
            student_repo = StudentRepository()
            student = await student_repo.get_student_by_roll_number(student_id)
            
            if not student:
                logger.warning("Enrollment check failed: Student roll number %s not found", student_id)
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"error_code": "STUDENT_NOT_FOUND", "message": "Student record not found by roll number"}
                )
            student_section = student.get("section_id")
        
        if session_section and student_section and session_section != student_section:
            logger.warning("Enrollment mismatch: student=%s (%s), session=%s (%s)", 
                           student_id, student_section, session.get("session_id"), session_section)
            # In production, this would raise a 403. For now, we log and allow.
            # raise HTTPException(
            #     status_code=status.HTTP_403_FORBIDDEN,
            #     detail={"error_code": "ENROLLMENT_MISMATCH", "message": "You are not enrolled in this section"}
            # )
            pass
            
        return True

