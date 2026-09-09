import base64
import hashlib
import json
import logging
import secrets
import warnings
from datetime import UTC, datetime, timedelta
from typing import Any

from cachetools import TTLCache
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.constants import SessionStatus
from app.core.security import create_access_token
from app.repositories.session_repository import ActiveSessionRepository, SessionRepository
from app.schemas.auth_schema import UserProfile

logger = logging.getLogger(__name__)

# Global TTL Cache for session details (60 seconds)
_session_cache = TTLCache(maxsize=100, ttl=60)


class SessionService:
    """Handle session management using repositories

    ARCHITECTURE (Split-Brain Resolution):
      - active_session_repo → ActiveSessions collection (live reads/writes)
      - session_repo        → sessions collection (archival reads/writes only)

    Every live-class query MUST use active_session_repo.
    session_repo is only for historical data and end-of-class archival.
    """

    def __init__(
        self,
        session_repo: SessionRepository | None = None,
        active_session_repo: ActiveSessionRepository | None = None,
    ):
        self.session_repo = session_repo or SessionRepository()
        self.active_session_repo = active_session_repo or ActiveSessionRepository()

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
        raise NotImplementedError("PostgreSQL migration pending")

    async def refresh_otp(self, session_id: str):
        """
        Rotate OTP for an active session (30-second lifetime)
        """

        # 1. Fetch current session — ActiveSessions only (source of truth for live sessions)
        session = await self.active_session_repo.get_live_session(session_id)
        if not session or getattr(session, "status", None) not in ("active", "igniting"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Active session not found"
            )

        # 2. Rate-Limiting Failsafe (v4.0 Hardening)
        # If the OTP was updated less than 30 seconds ago, reject the manual refresh
        # This prevents accidental "zombie" polling from the client.
        now = datetime.now(UTC)
        otp_updated_at = getattr(session, "otp_updated_at", None)

        if otp_updated_at:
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

        otp = "".join([str(secrets.randbelow(10)) for _ in range(settings.OTP_LENGTH)])

        # 4. Calculate new expiration
        expires_at = now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)

        # and also persist to sessions collection (archival copy with merge)
        otp_update = {
            "otp": otp,
            "otp_expires_at": expires_at,
            "otp_updated_at": datetime.now(UTC).isoformat(),
        }
        try:
            await self.active_session_repo.update(session_id, otp_update)
        except Exception as e:
            logger.warning("Failed to update ActiveSessions OTP for %s: %s", session_id, e)
        try:
            existing = await self.session_repo.get_by_id(session_id)
            if existing:
                await self.session_repo.update(session_id, otp_update)
        except Exception as e:
            logger.warning("Failed to archive OTP to sessions for %s: %s", session_id, e)

        return {
            "otp": otp,
            "expires_at": expires_at,
            "current_time": now,
            "seconds_remaining": settings.OTP_EXPIRY_SECONDS,
            "session_id": session_id,
        }

    async def get_active_session_by_room(self, room_id: str, board_id: str | None = None):
        """
        Get active session by room ID.
        Reads from ActiveSessions (source of truth for live sessions).
        Verifies hardware binding if board_id is provided (v5.0).
        """
        from app.services.board.smartboard_service import SmartBoardService

        session = await self.active_session_repo.find_one(room_id=room_id, status="active")
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No active session found for this room",
            )

        if board_id:
            if not await SmartBoardService.verify_device_binding(room_id, board_id):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "UNAUTHORIZED_HARDWARE",
                        "message": "Device not authorized for this room",
                    },
                )

        # 2. Query for active sessions in this room from ActiveSessions
        sessions = await self.active_session_repo.find_many(
            filters={"room_id": room_id, "status": "active"}, limit=1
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
            expires_delta=timedelta(hours=settings.BOARD_TOKEN_EXPIRY_HOURS),
        )

        ws_url = f"{settings.WS_BASE_URL}/ws/board?session_id={session_id}&token={access_token}"

        return {
            "status": "success",
            "message": "Session context recovered.",
            "session_id": session_id,
            "access_token": access_token,
            "websocket_url": ws_url,
            "websocket_protocol": "v3.1",
            "context_ids": {
                "faculty_id": session_data.get("faculty_id"),
                "subject_id": session_data.get("subject_id") or session_data.get("course_id"),
                "section_id": session_data.get("section_id"),
                "room_id": room_id,
            },
        }

    async def get_session_details(
        self, session_id: str, date_str: str | None = None
    ) -> dict[str, Any] | None:
        """
        Get session details using repository (cached for 60s).

        ARCHITECTURE (Split-Brain Resolution):
          - LIVE reads (date_str is None):     ActiveSessions ONLY. If not found,
                                                the session is dead — throw 404.
          - OFFLINE reads (date_str is set):   ActiveSessions → sessions (archival)
                                                → timetable overrides (offline fallback)
          - HISTORICAL reads:                  Not served through this method.
        """
        if session_id in _session_cache:
            cached: dict[str, Any] = _session_cache[session_id]
            return cached

        orm_session = await self.active_session_repo.get_live_session(session_id)

        # Offline/historical fallback chain: only when date_str is provided
        # (indicates an offline-sync or historical lookup, NOT a live scan).
        if not orm_session and date_str:
            orm_session = await self.session_repo.get_by_id(session_id)
        if not orm_session and date_str:
            return await self._resolve_offline_snapshot(session_id, date_str)

        if not orm_session:
            return None

        session: dict[str, Any] = {
            c.key: getattr(orm_session, c.key) for c in orm_session.__table__.columns
        }

        # Aggregate sharded count (from archival sessions collection)
        try:
            total_present = await self.session_repo.get_total_present_count(session["id"])
            session["total_students_present"] = total_present
        except Exception as e:
            logger.warning("Failed to aggregate present count for %s: %s", session_id, e)

        _session_cache[session_id] = session
        return session

    async def _resolve_offline_snapshot(self, slot_id: str, date_str: str) -> dict[str, Any] | None:
        """
        Synthesizes a session object for an offline ignition based on timetable data.
        Tries timetable_assignments first, falls back to legacy timetable_slots.
        Handles both new and legacy override ID formats.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    async def get_active_sessions(self):
        """
        Get all active sessions from ActiveSessions collection (source of truth).
        """
        results = await self.active_session_repo.find_many(
            filters={"status": "active"}, order_by="created_at", descending=True
        )
        return results

    async def end_session(self, session_id: str):
        """End an active session.

        Termination sequence:
          1. ActiveSessionsService.end_active_session() — deletes Redis keys,
             marks ActiveSessions doc terminal, archives to sessions collection
          2. Orphaned scan reconciliation
        """
        from app.services.auth.active_sessions_service import ActiveSessionsService

        await ActiveSessionsService.end_active_session(session_id, completion_status="ended")

        return {"success": True, "message": "Session ended"}

    async def update_session_status(
        self, session_id: str, new_status: str, device_info: dict | None = None
    ):
        """Update session status (active/paused/ended).

        Live sessions are read from ActiveSessions.
        Terminal states trigger end_active_session() for Redis + archival cleanup.
        """
        from app.services.auth.active_sessions_service import ActiveSessionsService

        session = await self.active_session_repo.get_live_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        if new_status not in ("active", "paused", "ended"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status: {new_status}. Must be active, paused, or ended.",
            )

        # Guard: verify legal state transition
        current_status = getattr(session, "status", "")
        current_normalized = SessionStatus.normalize(current_status)
        target_normalized = SessionStatus.normalize(new_status)
        SessionStatus.assert_can_transition(current_normalized, target_normalized)

        await self.active_session_repo.update(session_id, {"status": new_status})

        if new_status == "ended":
            try:
                await ActiveSessionsService.end_active_session(
                    session_id, completion_status="ended"
                )
            except Exception as e:
                logger.warning("Failed to end ActiveSession: %s", e)

        return {
            "success": True,
            "message": f"Session status updated to {new_status}",
            "status": new_status,
        }

    async def generate_rescue_seed(
        self, session_id: str, seed: str, device_info: dict | None = None
    ):
        """Generate and store a rescue seed for faculty device recovery"""

        session = await self.active_session_repo.get_live_session(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        if getattr(session, "status", None) != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Session is not active"
            )

        rescue_data = {
            "rescue_seed": seed,
            "rescue_seed_generated_at": datetime.now(UTC).isoformat(),
            "rescue_seed_device_info": device_info,
        }
        try:
            await self.active_session_repo.update(session_id, rescue_data)
        except Exception as e:
            logger.warning("Failed to update ActiveSessions rescue seed for %s: %s", session_id, e)
        try:
            existing = await self.session_repo.get_by_id(session_id)
            if existing:
                await self.session_repo.update(session_id, rescue_data)
        except Exception as e:
            logger.warning("Failed to archive rescue seed to sessions for %s: %s", session_id, e)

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
            student_section = getattr(student, "section_id", None)

        if session_section and student_section and session_section != student_section:
            logger.warning(
                "Enrollment mismatch: student=%s (%s), session=%s (%s)",
                student_id,
                student_section,
                session.get("session_id"),
                session_section,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "ENROLLMENT_MISMATCH",
                    "message": "You are not enrolled in this section",
                },
            )

        return True
