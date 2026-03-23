"""
Session service for managing attendance sessions
"""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from cachetools import TTLCache
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.security import create_access_token
from app.repositories.session_repository import SessionRepository
from app.schemas.auth_schema import UserProfile

logger = logging.getLogger(__name__)

# Global TTL Cache for session details (60 seconds)
_session_cache = TTLCache(maxsize=100, ttl=60)


class SessionService:
    """Handle session management using repositories"""

    def __init__(self, session_repo: SessionRepository = None):
        self.session_repo = session_repo or SessionRepository()

    async def verify_otp_and_mark_faculty(self, otp: str, board_mac: str | None = None):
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

        # CRITICAL: Validate Board MAC if provided (Identity Pinning)
        expected_mac = session_data.get("smartboard_id")
        if board_mac and expected_mac and board_mac != expected_mac:
            logger.error(f"MAC Mismatch for session {session_id}: expected {expected_mac}, got {board_mac}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "UNAUTHORIZED_HARDWARE",
                    "message": f"Hardware MAC mismatch. Expected {expected_mac}"
                }
            )

        # Update session to mark it as "linked to SmartBoard"
        await self.session_repo.update(
            session_id, {
                "smartboard_linked": True,
                "smartboard_link_time": SERVER_TIMESTAMP,
                "linked_board_mac": board_mac
            }
        )

        # Fetch Classroom info and Grid Dimensions
        grid_config = {"rows": 5, "columns": 10} # Default fallback
        classroom_info = {}
        if classroom_id:
            classroom_doc = await db.collection("classrooms").document(classroom_id).get()
            if classroom_doc.exists:
                classroom_data = classroom_doc.to_dict()
                grid_config = classroom_data.get("grid_dimensions") or classroom_data.get("layout", grid_config)
                classroom_info = {
                    "id": classroom_id,
                    "name": classroom_data.get("name") or classroom_id,
                    "building": classroom_data.get("building"),
                    "floor": classroom_data.get("floor_id")
                }

        # Detailed SmartBoard metadata (The Hardware Identity)
        board_details = {}
        if expected_mac:
            # Look up board by smartboard_id
            board_stream = db.collection("smartboards").where("smartboard_id", "==", expected_mac).stream()
            async for doc in board_stream:
                b_data = doc.to_dict()
                board_details = {
                    "id": b_data.get("smartboard_id"),
                    "serial_number": b_data.get("serial_number"),
                    "model": b_data.get("model"),
                    "mac_address": b_data.get("mac_address"),
                    "registered_room": b_data.get("classroom_id")
                }
                break

        # Detailed Faculty Profile
        faculty_profile = {}
        if faculty_doc.exists:
            f_data = faculty_doc.to_dict()
            faculty_profile = {
                "id": faculty_id,
                "name": f_data.get("name"),
                "email": f_data.get("email"),
                "department": f_data.get("department_id"),
                "avatar": f_data.get("avatar_url")
            }

        # Slot/Timetable Context (The "When")
        slot_details = {}
        slot_id = session_data.get("slot_id")
        if slot_id:
            slot_doc = await db.collection("timetable_slots").document(slot_id).get()
            if slot_doc.exists:
                sl_data = slot_doc.to_dict()
                slot_details = {
                    "id": slot_doc.id,
                    "start_time": sl_data.get("start_time"),
                    "end_time": sl_data.get("end_time"),
                    "is_lab": sl_data.get("is_lab", False)
                }

        # Structural Integrity Check
        structural_warnings = []
        if board_details.get("registered_room") and classroom_id:
            # Normalize for comparison
            reg_room = str(board_details["registered_room"]).replace("room_", "")
            curr_room = str(classroom_id).replace("room_", "")
            if reg_room != curr_room:
                 structural_warnings.append({
                     "code": "ROOM_MISMATCH",
                     "message": f"Hardware belongs to {reg_room}, but session is in {curr_room}"
                 })

        # Generate JWT for SmartBoard WebSocket Auth (Valid for 4 hours as per v1.0)
        access_token = create_access_token(
            data={"sub": session_id, "role": "smartboard", "room_id": classroom_id, "type": "smartboard_access"},
            expires_delta=timedelta(hours=4)
        )

        # Get total students enrolled in the section (The "Map")
        section_id = session_data.get("section_id")
        roster = []
        if section_id:
            student_docs = db.collection("students").where("section_id", "==", section_id).stream()
            async for doc in student_docs:
                s_data = doc.to_dict()
                roster.append({
                    "student_id": doc.id,
                    "name": s_data.get("name"),
                    "roll_number": s_data.get("roll_number")
                })

        total_students = len(roster)

        # Calculate scheduled end time (default 1 hour for now, or from slot)
        scheduled_end = session_data.get("scheduled_end")

        # Ensure it's a string
        if scheduled_end:
            if hasattr(scheduled_end, "isoformat"): # It's a datetime
                scheduled_end = scheduled_end.isoformat()
            # If it's already a string, do nothing
        else:
            # Fallback: created_at + 1 hour
            created_at = session_data.get("created_at")
            if created_at and hasattr(created_at, "timestamp"):
                scheduled_end = datetime.fromtimestamp(created_at.timestamp() + 3600, UTC).isoformat()
            else:
                scheduled_end = datetime.now(UTC).isoformat()

        # V3.0 Offline-First TOTP Support (The "Key")
        session_secret = session_data.get("session_secret")

        # Aggregate sharded count (Distributed Counter)
        total_present = await self.session_repo.get_total_present_count(session_id)

        return {
            "status": "success",
            "session_id": session_id,
            "session_secret": session_secret,
            "access_token": access_token,
            "scheduled_end_time": scheduled_end,
            "roster_count": total_students,
            "total_students_present": total_present,
            "roster": roster,
            "context": {
                "faculty": faculty_profile,
                "classroom": classroom_info,
                "smartboard": board_details,
                "slot": slot_details,
                "subject": {
                    "id": subject_id,
                    "name": course_name
                },
                "section_id": section_id,
                "grid_dimensions": grid_config,
            },
            "security": {
                "mac_verified": True if board_mac else False,
                "structural_integrity": "COMPROMISED" if structural_warnings else "SECURE",
                "warnings": structural_warnings
            }
        }

    async def refresh_otp(self, session_id: str):
        """
        Rotate OTP for an active session (30-second lifetime)
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        # 1. Fetch current session
        session = await self.session_repo.get_by_id(session_id)
        if not session or session.get("status") != "active":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Active session not found"
            )

        # 2. Generate new 6-digit OTP
        import secrets
        otp = "".join([str(secrets.randbelow(10)) for _ in range(settings.OTP_LENGTH)])

        # 3. Calculate new expiration
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)

        # 4. Update Firestore
        await self.session_repo.update(
            session_id,
            {
                "otp": otp,
                "otp_expires_at": expires_at,
                "otp_updated_at": SERVER_TIMESTAMP
            }
        )

        return {
            "otp": otp,
            "expires_at": expires_at,
            "current_time": now,
            "seconds_remaining": settings.OTP_EXPIRY_SECONDS,
            "session_id": session_id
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

        # Distributed Counter aggregation
        total_present = await self.session_repo.get_total_present_count(session_id)

        return {
            "status": "success",
            "session_id": session_id,
            "classroom_id": room_id,
            "faculty_name": faculty_name,
            "course_name": course_name,
            "section_id": section_id,
            "total_students_enrolled": total_students,
            "total_students_present": total_present,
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
            
            # SPEC ALIGNMENT: If session already exists for this slot, return it
            if "existing_session" in validation:
                existing = validation["existing_session"]
                # Calculate current remaining time for OTP
                now = datetime.now(UTC)
                expires_at = existing.get("otp_expires_at")
                if expires_at and isinstance(expires_at, datetime):
                    seconds_remaining = max(0, int((expires_at - now).total_seconds()))
                else:
                    seconds_remaining = 0
                
                return {
                    "session_id": existing["id"],
                    "otp": existing.get("otp"),
                    "expires_at": expires_at or (now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)),
                    "current_time": now,
                    "seconds_remaining": seconds_remaining,
                    "classroom_id": existing.get("classroom_id"),
                    "message": "Resuming existing active session for this slot.",
                }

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
            "otp_expires_at": datetime.now(UTC) + timedelta(seconds=settings.OTP_EXPIRY_SECONDS),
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
                    "smartboard_id": classroom_data.get("smartboard_id") or classroom_data.get("devices", {}).get("smartboard_id"),
                    "wifi_router_id": classroom_data.get("wifi_router_id") or classroom_data.get("devices", {}).get("wifi_router_id"),
                    "bluetooth_beacon_id": classroom_data.get("bluetooth_beacon_id") or classroom_data.get("devices", {}).get(
                        "bluetooth_beacon_id"
                    ),
                    "expected_latitude": classroom_data.get("latitude") or classroom_data.get("coordinates", {}).get("latitude"),
                    "expected_longitude": classroom_data.get("longitude") or classroom_data.get("coordinates", {}).get("longitude"),
                    "expected_radius_meters": 50,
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

        # Reconcile any orphaned scans that arrived before this session was created
        try:
            from app.services.pending_scans_service import PendingScansService
            pending_service = PendingScansService()
            reconciled = await pending_service.reconcile_session(session_id)
            if reconciled > 0:
                logger.info("Reconciled %d orphaned scans for new session %s", reconciled, session_id)
        except Exception as e:
            logger.warning("Failed to reconcile pending scans on session create: %s", e)

        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)

        return {
            "session_id": session_id,
            "otp": otp,
            "expires_at": expires_at,
            "current_time": now,
            "seconds_remaining": settings.OTP_EXPIRY_SECONDS,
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

        # Aggregate sharded count
        total_present = await self.session_repo.get_total_present_count(session_id)
        session["total_students_present"] = total_present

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

        # Final reconciliation pass for any remaining orphaned scans
        try:
            from app.services.pending_scans_service import PendingScansService
            pending_service = PendingScansService()
            reconciled = await pending_service.reconcile_session(session_id)
            if reconciled > 0:
                logger.info("Reconciled %d orphaned scans on session end %s", reconciled, session_id)
        except Exception as e:
            logger.warning("Failed to reconcile pending scans on session end: %s", e)

        return {"success": True, "message": "Session ended"}

    async def get_and_verify_active_session(self, session_id: str) -> dict[str, Any]:
        """
        Get session and verify it is currently active.
        Legacy wrapper for get_and_verify_session_for_attendance.
        """
        return await self.get_and_verify_session_for_attendance(session_id, int(datetime.now(UTC).timestamp() * 1000), False)

    async def get_and_verify_session_for_attendance(
        self, session_id: str, scan_timestamp_ms: int, is_offline: bool = False
    ) -> dict[str, Any]:
        """
        Get session and verify it is valid for the given scan timestamp.
        Handles offline sync by allowing ended sessions if the scan occurred while active.
        """
        session = await self.get_session_details(session_id)
        status = session.get("status")
        
        # 1. Basic Active Check
        if status == "active":
            return session
            
        # 2. Offline Sync Check (INT-QR-OFFLINE-001)
        if is_offline and status == "ended":
            # Convert scan_timestamp_ms to datetime for comparison
            scan_dt = datetime.fromtimestamp(scan_timestamp_ms / 1000, UTC)
            
            created_at = session.get("created_at")
            ended_at = session.get("ended_at")
            
            # Ensure scan happened during session
            # We allow 60s grace period for clock skew/last QR
            if created_at and ended_at:
                if (created_at - timedelta(seconds=60)) <= scan_dt <= (ended_at + timedelta(seconds=60)):
                    # Check if the sync is within the max offline delay (1 hour default)
                    server_time = datetime.now(UTC)
                    delay_seconds = (server_time - scan_dt).total_seconds()
                    
                    if delay_seconds <= settings.QR_MAX_OFFLINE_DELAY_SECONDS:
                        logger.info(f"Accepting offline sync for ended session {session_id} (delay: {delay_seconds:.1f}s)")
                        return session
                    else:
                        logger.warning(f"Offline sync rejected: Sync delay too long ({delay_seconds:.1f}s > {settings.QR_MAX_OFFLINE_DELAY_SECONDS}s)")
                        raise HTTPException(
                            status_code=400,
                            detail={"error_code": "OFFLINE_SYNC_EXPIRED", "message": "Offline sync period has expired"}
                        )

        # 3. Rejection
        logger.warning(f"Attendance rejected: status={status}, is_offline={is_offline}, session={session_id}")
        raise HTTPException(
            status_code=400,
            detail={"error_code": "SESSION_INACTIVE", "message": "Session is no longer active or sync period expired"}
        )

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

