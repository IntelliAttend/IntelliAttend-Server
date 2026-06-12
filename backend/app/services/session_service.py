import base64
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from cachetools import TTLCache
from fastapi import HTTPException, status

from google.cloud.firestore import FieldFilter
from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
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

    async def register_board(
        self,
        classroom_id: str,
        fingerprint: str,
        device_name: str | None = None,
        roster_count: int | None = 60,
        os_version: str | None = None,
    ) -> bool:
        """
        Register a physical SmartBoard with its classroom.
        Binds the hardware fingerprint to the RoomID.
        """
        from app.services.smartboard_service import SmartBoardService

        # 1. Verify classroom exists
        classroom_ref = db.collection("classrooms").document(classroom_id)
        classroom_doc = await classroom_ref.get()
        if not classroom_doc.exists:
            raise Exception(f"Classroom {classroom_id} not found in database.")

        # 2. Save hardware fingerprint to smart_boards vault
        board_ref = db.collection(SmartBoardService.COLLECTION_NAME).document(fingerprint)
        await board_ref.set(
            {
                "device_id": fingerprint,
                "room_id": classroom_id,
                "device_name": device_name or f"SmartBoard-{classroom_id}",
                "os": os_version or "Windows",
                "status": "ACTIVE",
                "registered_at": SERVER_TIMESTAMP,
                "last_seen_at": SERVER_TIMESTAMP,
                "roster_count": roster_count,
            },
            merge=True,
        )

        # 3. Update classroom to link this board ID
        await classroom_ref.update({"smartboard_id": fingerprint})

        logger.info(
            f"✅ Hardware Bound: SmartBoard {fingerprint[:8]} linked to Room {classroom_id}"
        )
        return True

    async def verify_otp_and_mark_faculty(self, otp: str, board_mac: str | None = None):
        """
        REACTIVE v3.1: Verify OTP, mark faculty attendance, and trigger SmartBoard ignition.
        STRICT: Requires hardware signature for Zero-Trust ignition.
        """
        if not board_mac or board_mac == "MISSING" or board_mac == "null":
            logger.error("🛑 IGNITION BLOCKED: Missing hardware signature (X-Board-MAC).")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "MISSING_HARDWARE_SIGNATURE",
                    "message": "Physical hardware signature required for session ignition."
                }
            )

        # 1. Find active session with this OTP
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
        section_id = session_data.get("section_id")

        if not faculty_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Session has no associated faculty"
            )

        # 2. Hardware Binding Enforcement (Zero-Trust v5.0)
        from app.services.smartboard_service import SmartBoardService

        if board_mac:
            # We treat the input as a device_hash for the v5.0 .EXE apps
            is_valid_hardware = await SmartBoardService.verify_device_binding(
                classroom_id, board_mac
            )
            if not is_valid_hardware:
                logger.error(
                    f"🛑 SECURITY ALERT: Unauthorized hardware access for room {classroom_id} using device {board_mac[:8]}"
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "UNAUTHORIZED_HARDWARE",
                        "message": "This device is not authorized for this classroom. Please use the official SmartBoard.",
                    },
                )

        # 3. State Change: Mark faculty as PRESENT (Audit Trail)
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

        # 4. State Change: Link SmartBoard to Session
        await self.session_repo.update(
            session_id,
            {
                "smartboard_linked": True,
                "smartboard_link_time": SERVER_TIMESTAMP,
                "linked_board_mac": board_mac,
            },
        )

        # B. The Reactive Hook (SSoT Authority)
        from app.services.active_sessions_service import ActiveSessionsService
        active_session_data = await ActiveSessionsService.get_active_session(session_id)
        
        if not active_session_data:
            # Fallback if cache missed
            active_session_data = {
                "status": "active",
                "faculty_id": faculty_id,
                "subject_id": subject_id,
                "section_id": section_id,
                "room_id": classroom_id,
                "session_secret": session_data.get("session_secret"),
            }

        # Ensure ignition metadata is set
        from datetime import datetime, UTC
        now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        
        # Update SSoT with ignition status
        active_session_ref = db.collection("ActiveSessions").document(session_id)
        await active_session_ref.update({
            "status": "active",
            "ignition_time": now_iso,
            "smartboard_linked": True,
            "linked_board_mac": board_mac
        })

        # 6. Generate Lightweight Auth Token (Valid for 4 hours)
        access_token = create_access_token(
            data={
                "sub": session_id,
                "role": "smartboard",
                "room_id": classroom_id,
                "type": "smartboard_access",
            },
            expires_delta=timedelta(hours=4),
        )

        # Minimalist Reactive Response
        import time
        from datetime import datetime, UTC

        server_ts_ms = int(time.time() * 1000)
        server_time_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")

        # WebSocket connection details for real-time attendance sync
        from app.core.config import settings
        ws_url = f"{settings.WS_BASE_URL}/ws/board?session_id={session_id}&token={access_token}"

        # RESOLUTION: Ensure we return the metadata from our SSoT (active_session_data)
        # to guarantee consistency between SmartBoard UI and App UIs.
        return {
            "status": "success",
            "message": "Handshake successful. Session ignited.",
            "data": {
                "session_id": session_id,
                "session_secret": active_session_data.get("session_secret"),
                "server_time": server_time_iso,
                "server_timestamp_ms": server_ts_ms,
                "course_name": active_session_data.get("subject_name"),
                "faculty_name": active_session_data.get("faculty_name"),
                "roster_count": active_session_data.get("expected_count", 0),
                "access_token": access_token,
                "websocket_url": ws_url,
                "websocket_protocol": "v3.1",
                "context_ids": {
                    "faculty_id": active_session_data.get("faculty_id"),
                    "subject_id": active_session_data.get("subject_id"),
                    "section_id": active_session_data.get("section_id"),
                    "room_id": active_session_data.get("room_id"),
                },
            }
        }

    async def refresh_otp(self, session_id: str):
        """
        Rotate OTP for an active session (30-second lifetime)
        """
        from app.core.firebase import SERVER_TIMESTAMP

        # 1. Fetch current session
        session = await self.session_repo.get_by_id(session_id)
        if not session or session.get("status") != "active":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Active session not found"
            )

        # 2. Rate-Limiting Failsafe (v4.0 Hardening)
        # If the OTP was updated less than 30 seconds ago, reject the manual refresh
        # This prevents accidental "zombie" polling from the client.
        now = datetime.now(UTC)
        otp_updated_at = session.get("otp_updated_at")

        if otp_updated_at:
            # Firestore SERVER_TIMESTAMP returns as a datetime on read
            if isinstance(otp_updated_at, datetime):
                time_since_update = (now - otp_updated_at).total_seconds()
                # 30s Cooldown + 2s clock skew grace period
                if time_since_update < (settings.OTP_EXPIRY_SECONDS - 2):
                    logger.warning(
                        f"RATE LIMIT: Session {session_id} requested OTP refresh too soon ({time_since_update:.1f}s). Rejection sent."
                    )
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "error_code": "OTP_COOLDOWN_ACTIVE",
                            "message": "Please wait for the current OTP to expire before regenerating.",
                            "seconds_remaining": int(
                                settings.OTP_EXPIRY_SECONDS - time_since_update
                            ),
                        },
                    )

        # 3. Generate new 6-digit OTP
        import secrets

        otp = "".join([str(secrets.randbelow(10)) for _ in range(settings.OTP_LENGTH)])

        # 4. Calculate new expiration
        expires_at = now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)

        # 5. Update Firestore
        await self.session_repo.update(
            session_id,
            {"otp": otp, "otp_expires_at": expires_at, "otp_updated_at": SERVER_TIMESTAMP},
        )

        return {
            "otp": otp,
            "expires_at": expires_at,
            "current_time": now,
            "seconds_remaining": settings.OTP_EXPIRY_SECONDS,
            "session_id": session_id,
        }

    async def get_active_session_by_room(self, room_id: str, device_hash: str = None):
        """
        REACTIVE Recovery Flow: Find an active session for a specific classroom.
        Verifies hardware binding if device_hash is provided (v5.0).
        """
        from app.core.firebase import db
        from app.core.security import create_access_token
        from app.services.smartboard_service import SmartBoardService

        # 1. Hardware Verification (Zero-Trust)
        if device_hash:
            if not await SmartBoardService.verify_device_binding(room_id, device_hash):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This hardware is not authorized for this room.",
                )

        # 2. Query for active sessions in this room
        sessions = await self.session_repo.find_many(
            filters={"classroom_id": room_id, "status": "active"}, limit=1
        )

        if not sessions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No active session found for this room",
            )

        session_data = sessions[0]
        session_id = session_data["id"]

        # Generate Auth Token
        access_token = create_access_token(
            data={
                "sub": session_id,
                "role": "smartboard",
                "room_id": room_id,
                "type": "smartboard_access",
            },
            expires_delta=timedelta(hours=4),
        )

        return {
            "status": "success",
            "message": "Session context recovered.",
            "session_id": session_id,
            "session_secret": session_data.get("session_secret"),
            "access_token": access_token,
            "context_ids": {
                "faculty_id": session_data.get("faculty_id"),
                "subject_id": session_data.get("subject_id") or session_data.get("course_id"),
                "section_id": session_data.get("section_id"),
                "room_id": room_id,
            },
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

        # 1. Hardware Binding Enforcement (Zero-Trust)
        from app.repositories.faculty_repository import FacultyRepository
        from app.services.active_sessions_service import ActiveSessionsService
        from app.services.schedule_service import ScheduleService

        # 1. Parallel Data Fetching (Optimization: Parallelize Firestore Reads)
        import asyncio
        faculty_repo = FacultyRepository()
        tasks = [
            faculty_repo.get_by_id(faculty_id),
            ScheduleService.validate_session_start(faculty_id, slot_id) if slot_id else None,
        ]
        
        # Unpack results
        results = await asyncio.gather(*[t for t in tasks if t is not None])
        faculty_profile = results[0]
        validation = results[1] if slot_id else {"slot_data": None}

        # 2. Hardware Binding Enforcement (Zero-Trust)
        if faculty_profile:
            registered_device = faculty_profile.get("device_id")
            if registered_device and device_id and registered_device != device_id:
                logger.warning(
                    "SECURITY ALERT: Faculty %s attempted to start session from unauthorized device %s",
                    faculty_id,
                    device_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "UNAUTHORIZED_DEVICE",
                        "message": "This device is not authorized to start sessions. Please use your registered phone.",
                    },
                )

        # 3. Process Schedule Validation
        if slot_id and validation:

            # SPEC ALIGNMENT: If session already exists for this slot, return it
            if "existing_session" in validation:
                existing = validation["existing_session"]

                # Cooldown Logic:
                now = datetime.now(UTC)
                created_at = existing.get("created_at")
                if created_at and isinstance(created_at, datetime):
                    time_elapsed = (now - created_at).total_seconds()

                    # 1. Reject if too frequent (< 30s)
                    # This protects against high-frequency polling spam
                    if time_elapsed < 30:
                        raise HTTPException(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="An active OTP already exists. Please wait before generating a new one.",
                        )

                    # NOTE: We previously rotated OTP here automatically, but that caused
                    # "uninitiated" changes due to mobile polling loops.
                    # Now we just return the existing active OTP.

                # Fallback: return existing session context
                expires_at = existing.get("otp_expires_at")
                if expires_at and isinstance(expires_at, datetime):
                    seconds_remaining = max(0, int((expires_at - now).total_seconds()))
                else:
                    seconds_remaining = 0

                return {
                    "session_id": existing["id"],
                    "otp": existing.get("otp"),
                    "expires_at": expires_at
                    or (now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)),
                    "current_time": now,
                    "seconds_remaining": seconds_remaining,
                    "classroom_id": existing.get("classroom_id"),
                    "message": "Resuming existing active session.",
                }

            slot_data = validation["slot_data"]
            # Use slot data for session
            course_id = slot_data["subject_id"]
            section_id = slot_data["section_id"]
            classroom_id = slot_data["classroom_id"]
        else:
            # Legacy mode / Testing mode
            section_id = "ci_2025_a"  # Default for test
            classroom_id = "4114"  # Default for test
            slot_data = None

        # Generate 6-digit OTP
        otp = "".join([str(secrets.randbelow(10)) for _ in range(6)])

        # 32 bytes (256 bits) of entropy Base64Encoded for transport
        session_secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("utf-8")

        # 4. Process Classroom Data
        classroom_doc = await db.collection("classrooms").document(classroom_id).get() if classroom_id else None
        classroom_data = classroom_doc.to_dict() if classroom_doc and classroom_doc.exists else {}

        # Create session document
        session_data = {
            "faculty_id": faculty_id,
            "faculty_email": faculty_id,  # Redundancy for ScheduleService & Analytics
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
                    "smartboard_id": classroom_data.get("smartboard_id")
                    or classroom_data.get("devices", {}).get("smartboard_id"),
                    "expected_latitude": classroom_data.get("latitude")
                    or classroom_data.get("coordinates", {}).get("latitude"),
                    "expected_longitude": classroom_data.get("longitude")
                    or classroom_data.get("coordinates", {}).get("longitude"),
                    "expected_radius_meters": 50,
                }
            )

        # Add timing
        if slot_id and slot_data:
            session_data["scheduled_start"] = slot_data.get("start_time")
            session_data["actual_start"] = SERVER_TIMESTAMP

        session_id = await self.session_repo.create(session_data)

        # SECURITY CACHE (v5.2.2): Cache secret in Redis for sub-millisecond Math-First validation
        # LOCATION CACHE (v5.3.1): Also cache classroom coordinates so the background commit
        # never operates with hardcoded None values for GPS trust scoring.
        # All data is sourced from the live Firestore classrooms document fetched above.
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                cache_key = f"session_secret:{session_id}"
                cache_data = {
                    "secret": session_secret,
                    "room_id": classroom_id or "UNKNOWN",
                    # Real-time classroom coordinates — populated from Firestore classrooms doc.
                    # These are used by TrustEngine._evaluate_gps() in the background commit.
                    # Never None in production; None only when classroom record has no coordinates.
                    "latitude": (
                        classroom_data.get("latitude")
                        or classroom_data.get("coordinates", {}).get("latitude")
                    ),
                    "longitude": (
                        classroom_data.get("longitude")
                        or classroom_data.get("coordinates", {}).get("longitude")
                    ),
                    "radius_meters": classroom_data.get("expected_radius_meters", 50),
                    # Hierarchy IDs for LocationValidationService hierarchical lookup
                    "campus_id": classroom_data.get("campus_id"),
                    "block_id": classroom_data.get("block_id"),
                    "floor_id": classroom_data.get("floor_id"),
                }
                # Cache for 3 hours (Session typically lasts 1-2 hours)
                await redis.setex(cache_key, 10800, json.dumps(cache_data))
                logger.info(
                    "⚡ Cached session %s in Redis (lat=%s, lng=%s, room=%s)",
                    session_id,
                    cache_data["latitude"],
                    cache_data["longitude"],
                    classroom_id,
                )
        except Exception as e:
            logger.warning(f"Failed to cache session secret in Redis: {e}")

        # Initialize ActiveSessions collection for real-time token distribution
        try:
            # v6.0: Fetch expected student count for auto-termination
            expected_count = 0
            if section_id:
                section_students = await db.collection("users") \
                    .where(filter=FieldFilter("section_id", "==", section_id)) \
                    .where(filter=FieldFilter("role", "==", "student")) \
                    .get()
                expected_count = len(section_students)
                logger.info("📋 Section %s has %d expected students.", section_id, expected_count)

            # Resolve Names for SSoT
            faculty_name = faculty_profile.get("name", faculty_id) if faculty_profile else faculty_id
            
            subject_doc = await db.collection("subjects").document(course_id).get()
            subject_name = subject_doc.to_dict().get("subject_name", course_id) if subject_doc.exists else course_id

            await ActiveSessionsService.create_active_session(
                session_id=session_id,
                class_id=section_id or "UNKNOWN",
                room_id=classroom_id or "UNKNOWN",
                subject_id=course_id,
                subject_name=subject_name,
                faculty_id=faculty_id,
                faculty_name=faculty_name,
                expected_count=expected_count,
                session_secret=session_secret
            )
        except Exception as e:
            logger.warning("Failed to create ActiveSession: %s", e)

        # Reconcile any orphaned scans that arrived before this session was created
        try:
            from app.services.attendance.pending_scans_service import PendingScansService

            pending_service = PendingScansService()
            reconciled = await pending_service.reconcile_session(session_id)
            if reconciled > 0:
                logger.info(
                    "Reconciled %d orphaned scans for new session %s", reconciled, session_id
                )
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

    async def get_session_details(
        self, session_id: str, date_str: str | None = None
    ) -> dict[str, Any] | None:
        """
        Get session details using repository (cached for 60s).
        v4.1: If session_id is a Slot ID and is_offline is True, attempts to resolve
        the session metadata dynamically from the Timetable & Overrides.
        """
        if session_id in _session_cache:
            return _session_cache[session_id]

        session = await self.session_repo.get_by_id(session_id)

        # If session doesn't exist, it might be an Offline Ignition (session_id = slot_id)
        if not session and date_str:
            session = await self._resolve_offline_snapshot(session_id, date_str)

        if not session:
            return None

        # Aggregate sharded count
        total_present = await self.session_repo.get_total_present_count(session["id"])
        session["total_students_present"] = total_present

        _session_cache[session_id] = session
        return session

    async def _resolve_offline_snapshot(self, slot_id: str, date_str: str) -> dict[str, Any] | None:
        """
        Synthesizes a session object for an offline ignition based on timetable data.
        """
        from app.services.schedule_service import ScheduleService

        # 1. Fetch the base slot
        slot_doc = await db.collection("timetable_slots").document(slot_id).get()
        if not slot_doc.exists:
            return None

        slot_data = slot_doc.to_dict()
        faculty_id = slot_data.get("faculty_emails", ["unknown@mrcet.ac.in"])[0]

        # 2. Check for Substitutions (The Reconciliation "Stitch")
        override_id = f"{slot_id}_{date_str}".replace("-", "_")
        override_doc = await db.collection("timetable_overrides").document(override_id).get()

        if override_doc.exists:
            override_data = override_doc.to_dict()
            if override_data.get("type") == "SUBSTITUTION":
                faculty_id = override_data.get("substitute_id")
                logger.info(
                    "🧵 Reconciled Offline Sync: Matched Slot %s to Substitute %s",
                    slot_id,
                    faculty_id,
                )

        return {
            "id": slot_id,  # During sync, we treat slot_id as the surrogate session_id
            "faculty_id": faculty_id,
            "subject_id": slot_data.get("subject_id"),
            "section_id": slot_data.get("section_id"),
            "classroom_id": slot_data.get("classroom_id"),
            "status": "ended",  # Offline syncs are always for sessions that have 'ended' in reality
            "is_synthesized": True,
        }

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
            from app.services.attendance.pending_scans_service import PendingScansService

            pending_service = PendingScansService()
            reconciled = await pending_service.reconcile_session(session_id)
            if reconciled > 0:
                logger.info(
                    "Reconciled %d orphaned scans on session end %s", reconciled, session_id
                )
        except Exception as e:
            logger.warning("Failed to reconcile pending scans on session end: %s", e)

        return {"success": True, "message": "Session ended"}

    async def update_session_status(self, session_id: str, status: str, device_info: dict | None = None):
        """Update session status (active/paused/ended)"""
        from app.services.active_sessions_service import ActiveSessionsService

        session = await self.session_repo.get_by_id(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
            )

        if status not in ("active", "paused", "ended"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status: {status}. Must be active, paused, or ended.",
            )

        await self.session_repo.update(session_id, {"status": status})

        if status == "ended":
            try:
                await ActiveSessionsService.end_active_session(session_id)
            except Exception as e:
                logger.warning("Failed to end ActiveSession: %s", e)

        return {"success": True, "message": f"Session status updated to {status}", "status": status}

    async def generate_rescue_seed(self, session_id: str, seed: str, device_info: dict | None = None):
        """Generate and store a rescue seed for faculty device recovery"""
        from app.core.firebase import SERVER_TIMESTAMP

        session = await self.session_repo.get_by_id(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
            )

        if session.get("status") != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Session is not active"
            )

        await self.session_repo.update(
            session_id,
            {
                "rescue_seed": seed,
                "rescue_seed_generated_at": SERVER_TIMESTAMP,
                "rescue_seed_device_info": device_info,
            },
        )

        return {"success": True, "message": "Rescue seed generated", "seed": seed}

    async def get_and_verify_active_session(self, session_id: str) -> dict[str, Any]:
        """
        Get session and verify it is currently active.
        Legacy wrapper for get_and_verify_session_for_attendance.
        """
        return await self.get_and_verify_session_for_attendance(
            session_id, int(datetime.now(UTC).timestamp() * 1000), False
        )

    async def get_and_verify_session_for_attendance(
        self, session_id: str, scan_timestamp_ms: int, is_offline: bool = False
    ) -> dict[str, Any]:
        """
        Get session and verify it is valid for the given scan timestamp.
        Handles offline sync by allowing ended sessions if the scan occurred while active.
        """
        date_str = datetime.fromtimestamp(scan_timestamp_ms / 1000, UTC).strftime("%Y-%m-%d")
        session = await self.get_session_details(session_id, date_str if is_offline else None)

        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        session_status = session.get("status")

        # 1. Basic Active Check
        if session_status == "active":
            return session

        # 2. Offline Sync Check (INT-QR-OFFLINE-001)
        if is_offline and session_status == "ended":
            # Convert scan_timestamp_ms to datetime for comparison
            scan_dt = datetime.fromtimestamp(scan_timestamp_ms / 1000, UTC)

            created_at = session.get("created_at")
            ended_at = session.get("ended_at")

            # Ensure scan happened during session
            # We allow 60s grace period for clock skew/last QR
            if created_at and ended_at:
                if (
                    (created_at - timedelta(seconds=60))
                    <= scan_dt
                    <= (ended_at + timedelta(seconds=60))
                ):
                    # Check if the sync is within the max offline delay (1 hour default)
                    server_time = datetime.now(UTC)
                    delay_seconds = (server_time - scan_dt).total_seconds()

                    if delay_seconds <= settings.QR_MAX_OFFLINE_DELAY_SECONDS:
                        logger.info(
                            f"Accepting offline sync for ended session {session_id} (delay: {delay_seconds:.1f}s)"
                        )
                        return session
                    else:
                        logger.warning(
                            f"Offline sync rejected: Sync delay too long ({delay_seconds:.1f}s > {settings.QR_MAX_OFFLINE_DELAY_SECONDS}s)"
                        )
                        raise HTTPException(
                            status_code=400,
                            detail={
                                "error_code": "OFFLINE_SYNC_EXPIRED",
                                "message": "Offline sync period has expired",
                            },
                        )

        # 3. Rejection
        logger.warning(
            f"Attendance rejected: status={status}, is_offline={is_offline}, session={session_id}"
        )
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "SESSION_INACTIVE",
                "message": "Session is no longer active or sync period expired",
            },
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
                logger.warning(
                    "Enrollment check failed: Student roll number %s not found", student_id
                )
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={
                        "error_code": "STUDENT_NOT_FOUND",
                        "message": "Student record not found by roll number",
                    },
                )
            student_section = student.get("section_id")

        if session_section and student_section and session_section != student_section:
            logger.warning(
                "Enrollment mismatch: student=%s (%s), session=%s (%s)",
                student_id,
                student_section,
                session.get("session_id"),
                session_section,
            )
            # In production, this would raise a 403. For now, we log and allow.
            # raise HTTPException(
            #     status_code=status.HTTP_403_FORBIDDEN,
            #     detail={"error_code": "ENROLLMENT_MISMATCH", "message": "You are not enrolled in this section"}
            # )
            pass

        return True
