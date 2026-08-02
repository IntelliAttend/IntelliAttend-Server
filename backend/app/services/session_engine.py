"""
SessionManager — Single authority for AttendanceSession lifecycle.

Owns:
  - Creating sessions in PostgreSQL
  - Transitioning session status (IDLE → PREPARING → IGNITING → ACTIVE → CLOSED)
  - Expiring stale sessions
  - Ending sessions
  - Computing session metadata (roster count, faculty name, course name)
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status

from app.core import redis as redis_core
from app.core.constants import SessionStatus
from app.core.database import get_session_factory
from app.models.attendance_session import AttendanceSession
from app.repositories.session_repository import SessionRepository

logger = logging.getLogger(__name__)


@dataclass
class SessionHandle:
    """Lightweight session data transfer object."""

    id: str
    faculty_id: str
    section_id: str
    course_code: str
    room_id: str
    slot_id: int | None
    status: str
    version: int
    academic_year: str | None
    semester: str | None
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    submitted_at: datetime | None

    @classmethod
    def from_model(cls, model: AttendanceSession) -> "SessionHandle":
        return cls(
            id=model.id,
            faculty_id=model.faculty_id,
            section_id=model.section_id,
            course_code=model.course_code,
            room_id=model.room_id or "",
            slot_id=model.slot_id,
            status=model.status,
            version=model.version,
            academic_year=getattr(model, "academic_year", None),
            semester=getattr(model, "semester", None),
            created_at=model.created_at,
            started_at=model.started_at,
            ended_at=model.ended_at,
            submitted_at=model.submitted_at,
        )


@dataclass
class CorrectionRecord:
    """Audit trail for post-submission corrections."""

    session_id: str
    student_id: str
    old_status: str
    new_status: str
    reason: str
    admin_id: str
    corrected_at: datetime


class SessionEngine:
    """Single authority for all session state transitions."""

    def __init__(self):
        self._repo = SessionRepository()

    async def create_session(
        self,
        faculty_id: str,
        section_id: str,
        course_code: str,
        room_id: str,
        slot_id: int | None = None,
        academic_year: str | None = None,
        semester: str | None = None,
    ) -> SessionHandle:
        """Create a new session in PostgreSQL with status=PREPARING.

        Returns a SessionHandle with all session metadata.
        Does NOT write to Redis — RuntimeStateManager handles that.
        """
        from app.core.session_id import generate_deterministic_session_id

        session_id = generate_deterministic_session_id(
            slot_id=str(slot_id) if slot_id else None,
            section_id=section_id,
        )

        now = datetime.now(UTC).replace(tzinfo=None)
        data = {
            "id": session_id,
            "course_code": course_code,
            "section_id": section_id,
            "faculty_id": faculty_id,
            "room_id": room_id,
            "slot_id": slot_id,
            "academic_year": academic_year,
            "semester": semester,
            "status": SessionStatus.PREPARING,
            "version": 1,
            "created_at": now,
            "started_at": now,
        }

        session = await self._repo.create(data)
        logger.info(
            "SessionManager: created session %s (faculty=%s, section=%s, status=%s)",
            session_id,
            faculty_id,
            section_id,
            SessionStatus.PREPARING,
        )
        return SessionHandle.from_model(session)

    async def create_session_from_mobile(
        self,
        faculty_id: str,
        course_id: str,
        slot_id: str | None = None,
        device_id: str | None = None,
        biometric_verified: bool = False,
    ) -> dict:
        """Create a new attendance session from faculty mobile app.

        Full flow: hardware check → schedule validation → OTP generation →
        session creation → Redis cache → WebSocket broadcast.

        Returns session context with OTP for SmartBoard ignition.
        """
        import asyncio
        import base64
        import json
        import secrets

        from app.core.config import settings
        from app.repositories.faculty_repository import FacultyRepository
        from app.services.schedule_service import ScheduleService

        faculty_repo = FacultyRepository()
        tasks = [
            faculty_repo.get_by_id(faculty_id),
            ScheduleService.validate_session_start(faculty_id, slot_id) if slot_id else None,
        ]

        results = await asyncio.gather(*[t for t in tasks if t is not None])
        faculty_profile = results[0]
        validation = results[1] if slot_id else {"slot_data": None}

        # Hardware Binding Enforcement (Zero-Trust)
        if faculty_profile:
            registered_device = faculty_profile.get("device_id")
            if registered_device and device_id and registered_device != device_id:
                logger.warning(
                    "SECURITY: Faculty %s attempted session from unauthorized device %s",
                    faculty_id,
                    device_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "UNAUTHORIZED_DEVICE",
                        "message": "This device is not authorized to start sessions.",
                    },
                )

        # Process Schedule Validation
        if slot_id and validation:
            if "existing_session" in validation:
                existing = validation["existing_session"]
                now = datetime.now(UTC)
                created_at = existing.get("created_at")
                if created_at and isinstance(created_at, datetime):
                    time_elapsed = (now - created_at).total_seconds()
                    if time_elapsed < 30:
                        raise HTTPException(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="An active OTP already exists. Please wait before generating a new one.",
                        )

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
            course_id = slot_data["subject_id"]
            section_id = slot_data["section_id"]
            classroom_id = slot_data["classroom_id"]
        else:
            section_id = "ci_2025_a"
            classroom_id = "4114"
            slot_data = None

        # Generate OTP and session secret
        otp = "".join([str(secrets.randbelow(10)) for _ in range(6)])
        session_secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("utf-8")

        # Create session in PostgreSQL
        now = datetime.now(UTC)
        session_data = {
            "course_code": course_id,
            "section_id": section_id,
            "faculty_id": faculty_id,
            "room_id": classroom_id,
            "slot_id": int(slot_id) if slot_id else None,
            "otp": otp,
            "otp_expires_at": now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS),
            "session_secret": session_secret,
            "status": SessionStatus.IGNITING,
            "version": 1,
            "biometric_verified": biometric_verified,
            "smartboard_linked": False,
        }

        if slot_id and slot_data:
            session_data["scheduled_start"] = slot_data.get("start_time")

        session = await self._repo.create(session_data)
        session_id = session.id

        # Cache secret in RuntimeStateStore
        try:
            from app.services.runtime_state_store import runtime_state_store

            await runtime_state_store.set(
                f"session_secret:{session_id}",
                {"secret": session_secret, "room_id": classroom_id or "UNKNOWN"},
                ttl=10800,
            )
        except Exception as e:
            logger.warning("Failed to cache session secret: %s", e)

        # Initialize ActiveSessions (legacy — will be removed)
        try:
            from app.services.active_sessions_service import ActiveSessionsService

            expected_count = 0
            if section_id:
                from app.services.academic.student_service import StudentService

                students = await StudentService.get_students_by_section(section_id)
                expected_count = len(students)

            faculty_name = (
                faculty_profile.get("name", faculty_id) if faculty_profile else faculty_id
            )

            await ActiveSessionsService.create_active_session(
                session_id=session_id,
                class_id=section_id or "UNKNOWN",
                room_id=classroom_id or "UNKNOWN",
                subject_id=course_id,
                subject_name=course_id,
                faculty_id=faculty_id,
                faculty_name=faculty_name,
                expected_count=expected_count,
                session_secret=session_secret,
            )
        except Exception as e:
            logger.warning("Failed to create ActiveSession: %s", e)

        # Broadcast WebSocket event
        try:
            from app.services.system.broadcast_helper import build_section_event
            from app.services.system.websocket_manager import manager

            section_payload = build_section_event("session_igniting")
            await manager.broadcast_to_section(section_id, section_payload)
        except Exception as e:
            logger.warning("WebSocket broadcast failed: %s", e)

        expires_at = now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)
        return {
            "session_id": session_id,
            "state": SessionStatus.IGNITING,
            "version": 1,
            "server_time": now.isoformat(),
            "otp": otp,
            "expires_at": expires_at,
            "seconds_remaining": settings.OTP_EXPIRY_SECONDS,
            "classroom_id": classroom_id,
            "faculty_name": faculty_profile.get("name", faculty_id)
            if faculty_profile
            else faculty_id,
            "course_name": course_id,
        }

    async def transition(self, session_id: str, target_status: str) -> SessionHandle:
        """Validate legal transition, increment version, update PostgreSQL.

        Calls RuntimeStateManager.set_session_state() after successful transition.
        """
        session = await self._repo.get_by_id(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={
                    "error_code": "SESSION_EXPIRED",
                    "message": "Session expired or not yet created. Please generate a new PIN.",
                },
            )

        SessionStatus.assert_can_transition(session.status, target_status)

        session.version += 1
        session.status = target_status
        if target_status == SessionStatus.CLOSED:
            session.ended_at = datetime.now(UTC).replace(tzinfo=None)
        elif target_status == SessionStatus.ACTIVE and session.started_at is None:
            session.started_at = datetime.now(UTC).replace(tzinfo=None)

        session = await self._repo.update(session)

        # Update Redis section state
        try:
            from app.services.runtime_state_store import runtime_state_store

            await runtime_state_store.set_section_state(
                session.section_id,
                {
                    "state": target_status,
                    "session_id": session_id,
                    "event": f"session_{target_status.lower()}",
                    "version": int(datetime.now(UTC).timestamp() * 1000),
                },
            )
        except Exception as e:
            logger.warning(
                "SessionManager: failed to update Redis section state for %s: %s", session_id, e
            )

        logger.info(
            "SessionManager: transitioned session %s → %s (v=%d)",
            session_id,
            target_status,
            session.version,
        )
        return SessionHandle.from_model(session)

    async def get_session(self, session_id: str) -> SessionHandle | None:
        """Read session from PostgreSQL. Returns None if not found."""
        session = await self._repo.get_by_id(session_id)
        if not session:
            return None
        return SessionHandle.from_model(session)

    async def end_session(self, session_id: str, force: bool = False) -> SessionHandle:
        """End a session: transition to CLOSED, cleanup Redis, recompute summaries.

        When force=True (background tasks), bypasses submit-before-end check.
        When force=False (faculty action), requires submitted_at to be set.
        """
        session = await self._repo.get_by_id(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "SESSION_NOT_FOUND", "message": "Session not found."},
            )

        if not force and session.submitted_at is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "ATTENDANCE_NOT_SUBMITTED",
                    "message": "Attendance must be submitted before ending the session.",
                },
            )

        if force and session.submitted_at is None:
            logger.warning(
                "SessionManager: force-closing session %s without submitted_at", session_id
            )

        handle = await self.transition(session_id, SessionStatus.CLOSED)

        # Cleanup Redis
        try:
            from app.services.runtime_state_store import runtime_state_store

            await runtime_state_store.cleanup_session(session_id)
        except Exception as e:
            logger.warning("SessionManager: Redis cleanup failed for %s: %s", session_id, e)

        # Recompute attendance summaries
        try:
            from app.services.attendance.summary_service import AttendanceSummaryService

            updated = await AttendanceSummaryService.recompute_for_session(session_id)
            logger.info(
                "SessionManager: recomputed summary for %d students (session=%s)",
                updated,
                session_id,
            )
        except Exception as e:
            logger.warning("SessionManager: summary recomputation failed for %s: %s", session_id, e)

        return handle

    async def expire_stale_sessions(self) -> int:
        """Close ACTIVE/IGNITING sessions whose timetable slot has expired.

        Called by TaskSupervisor every 5 minutes.
        """
        closed_count = 0
        try:
            from app.api.v1.session import _is_slot_current

            active_sessions = await self._repo.find_many(
                filters={"status": SessionStatus.ACTIVE}, limit=50
            )
            igniting_sessions = await self._repo.find_many(
                filters={"status": SessionStatus.IGNITING}, limit=50
            )

            for session in active_sessions + igniting_sessions:
                slot_id = getattr(session, "slot_id", None)
                if slot_id and not await _is_slot_current(slot_id):
                    logger.info(
                        "SessionManager: auto-closing stale session %s (slot %s, status=%s)",
                        session.id,
                        slot_id,
                        session.status,
                    )
                    try:
                        await self.end_session(session.id, force=True)
                        closed_count += 1
                    except Exception as e:
                        logger.warning(
                            "SessionManager: failed to close session %s: %s", session.id, e
                        )
        except Exception as e:
            logger.error("SessionManager: expire_stale_sessions failed: %s", e)

        return closed_count

    async def apply_correction(
        self,
        session_id: str,
        student_id: str,
        new_status: str,
        reason: str,
        admin_id: str,
    ) -> CorrectionRecord:
        """Post-submission attendance correction with audit trail."""
        from sqlalchemy import select

        from app.models.attendance_session import AttendanceRecord

        factory = get_session_factory()
        async with factory() as db:
            # Find existing record
            stmt = select(AttendanceRecord).where(
                AttendanceRecord.session_id == session_id,
                AttendanceRecord.student_id == student_id,
            )
            result = await db.execute(stmt)
            record = result.scalar_one_or_none()

            old_status = record.status if record else "none"

            if record:
                record.status = new_status
                record.scanned_at = datetime.now(UTC).replace(tzinfo=None)
            else:
                record = AttendanceRecord(
                    session_id=session_id,
                    student_id=student_id,
                    status=new_status,
                    confidence_score=1.0,
                    device_id=f"CORRECTION_{admin_id}",
                    scanned_at=datetime.now(UTC).replace(tzinfo=None),
                )
                db.add(record)

            await db.commit()

        logger.info(
            "SessionManager: correction applied session=%s student=%s %s→%s by=%s reason=%s",
            session_id,
            student_id,
            old_status,
            new_status,
            admin_id,
            reason,
        )

        return CorrectionRecord(
            session_id=session_id,
            student_id=student_id,
            old_status=old_status,
            new_status=new_status,
            reason=reason,
            admin_id=admin_id,
            corrected_at=datetime.now(UTC),
        )

    async def resolve_metadata(
        self, faculty_id: str, subject_id: str, section_id: str
    ) -> tuple[str, str, int]:
        """Best-effort fetch of human-readable metadata.

        Returns (course_name, faculty_name, roster_count).
        """
        import asyncio

        course_name = subject_id
        faculty_name = faculty_id.split("@")[0] if "@" in faculty_id else faculty_id
        roster_count = 0

        async def _fetch_subject():
            nonlocal course_name
            try:
                from app.core.doc_cache import get_cached_doc

                data = await get_cached_doc("subjects", subject_id)
                if data:
                    course_name = data.get("subject_name") or course_name
            except Exception as e:
                logger.warning("_fetch_subject failed for %s: %s", subject_id, e)

        async def _fetch_faculty():
            nonlocal faculty_name
            try:
                from app.core.doc_cache import get_cached_doc

                data = await get_cached_doc("faculties", faculty_id)
                if data:
                    faculty_name = data.get("name") or faculty_name
            except Exception as e:
                logger.warning("_fetch_faculty failed for %s: %s", faculty_id, e)

        async def _fetch_roster():
            nonlocal roster_count
            try:
                from sqlalchemy import func, select

                from app.models.enrollment import Enrollment

                factory = get_session_factory()
                async with factory() as db:
                    stmt = (
                        select(func.count())
                        .select_from(Enrollment)
                        .where(Enrollment.section_id == section_id)
                    )
                    result = await db.execute(stmt)
                    roster_count = result.scalar() or 0
            except Exception as e:
                logger.warning("_fetch_roster failed for %s: %s", section_id, e)

        await asyncio.gather(_fetch_subject(), _fetch_faculty(), _fetch_roster())
        return course_name, faculty_name, roster_count

    async def get_active_sessions(self) -> list[dict]:
        """Get all active sessions. Used by faculty/admin dashboard."""
        results = await self._repo.find_many(
            filters={"status": SessionStatus.ACTIVE}, order_by="created_at", descending=True
        )
        return results

    async def get_active_session_by_room(
        self, room_id: str, device_hash: str | None = None
    ) -> dict:
        """Find an active session for a specific classroom.

        Verifies hardware binding if device_hash is provided (Zero-Trust).
        Returns session dict with access_token for SmartBoard recovery.
        """
        from datetime import timedelta

        from app.core.security import create_access_token

        # 1. Hardware Verification (Zero-Trust)
        if device_hash:
            from app.services.smartboard_service import SmartBoardService

            if not await SmartBoardService.verify_device_binding(room_id, device_hash):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This hardware is not authorized for this room.",
                )

        # 2. Query for active sessions in this room
        sessions = await self._repo.find_many(
            filters={"room_id": room_id, "status": SessionStatus.ACTIVE}, limit=1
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

    async def verify_otp_and_mark_faculty(self, otp: str, board_mac: str | None = None) -> dict:
        """Verify OTP, mark faculty attendance, and trigger SmartBoard ignition.

        Requires hardware signature for Zero-Trust ignition.
        """
        from datetime import timedelta

        from app.core.security import create_access_token

        if not board_mac or board_mac in ("MISSING", "null"):
            logger.error("IGNITION BLOCKED: Missing hardware signature (X-Board-MAC).")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "MISSING_HARDWARE_SIGNATURE",
                    "message": "Physical hardware signature required for session ignition.",
                },
            )

        # 1. Find active session with this OTP
        sessions = await self._repo.find_many(
            filters={"otp": otp, "status": SessionStatus.ACTIVE}, limit=1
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
        classroom_id = session_data.get("classroom_id") or session_data.get("room_id")
        section_id = session_data.get("section_id")

        if not faculty_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Session has no associated faculty",
            )

        # 2. Hardware Binding Enforcement (Zero-Trust)
        from app.services.smartboard_service import SmartBoardService

        if board_mac:
            is_valid = await SmartBoardService.verify_device_binding(classroom_id, board_mac)
            if not is_valid:
                logger.error(
                    "SECURITY ALERT: Unauthorized hardware for room %s, device %s",
                    classroom_id,
                    board_mac[:8],
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "UNAUTHORIZED_HARDWARE",
                        "message": "This device is not authorized for this classroom.",
                    },
                )

        # 3. Mark faculty as present
        await self._repo.update(
            session_id,
            {
                "smartboard_linked": True,
                "linked_board_mac": board_mac,
            },
        )

        # 4. Transition session to ACTIVE
        await self.transition(session_id, SessionStatus.ACTIVE)

        # 5. Generate Auth Token
        access_token = create_access_token(
            data={
                "sub": session_id,
                "role": "smartboard",
                "room_id": classroom_id,
                "type": "smartboard_access",
            },
            expires_delta=timedelta(hours=4),
        )

        return {
            "status": "success",
            "message": "OTP verified. Faculty ignition complete.",
            "session_id": session_id,
            "session_secret": session_data.get("session_secret"),
            "access_token": access_token,
            "context_ids": {
                "faculty_id": faculty_id,
                "subject_id": subject_id,
                "section_id": section_id,
                "room_id": classroom_id,
            },
        }

    async def refresh_otp(self, session_id: str) -> dict:
        """Rotate OTP for an active session (30-second lifetime)."""
        import secrets

        from app.core.config import settings

        session = await self._repo.get_by_id(session_id)
        if not session or session.status not in (SessionStatus.ACTIVE, SessionStatus.IGNITING):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Active session not found"
            )

        # Rate-limiting: reject if OTP updated less than OTP_EXPIRY_SECONDS ago
        now = datetime.now(UTC)
        otp_updated_at = getattr(session, "otp_updated_at", None)
        if otp_updated_at and isinstance(otp_updated_at, datetime):
            time_since = (now - otp_updated_at).total_seconds()
            if time_since < (settings.OTP_EXPIRY_SECONDS - 2):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "error_code": "OTP_COOLDOWN_ACTIVE",
                        "message": "Please wait for the current OTP to expire before regenerating.",
                        "seconds_remaining": int(settings.OTP_EXPIRY_SECONDS - time_since),
                    },
                )

        # Generate new OTP
        otp = "".join([str(secrets.randbelow(10)) for _ in range(settings.OTP_LENGTH)])
        expires_at = now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS)

        session.otp = otp
        session.otp_expires_at = expires_at
        session.version += 1
        await self._repo.update(session)

        return {
            "session_id": session_id,
            "state": SessionStatus.ACTIVE,
            "version": session.version,
            "server_time": now.isoformat(),
            "otp": otp,
            "expires_at": expires_at,
            "seconds_remaining": settings.OTP_EXPIRY_SECONDS,
        }

    async def generate_rescue_seed(
        self, session_id: str, seed: str, device_info: dict | None = None
    ) -> dict:
        """Generate and store a rescue seed for faculty device recovery."""
        session = await self._repo.get_by_id(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        if session.status != SessionStatus.ACTIVE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Session is not active"
            )

        session.rescue_seed = seed
        session.version += 1
        await self._repo.update(session)

        now = datetime.now(UTC)
        return {
            "session_id": session_id,
            "state": SessionStatus.ACTIVE,
            "version": session.version,
            "server_time": now.isoformat(),
            "seed": seed,
        }

    async def update_session_status(
        self, session_id: str, new_status: str, device_info: dict | None = None
    ) -> dict:
        """Update session status (active/paused/ended)."""
        session = await self._repo.get_by_id(session_id)
        if not session:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        if new_status not in ("active", "paused", "ended"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status: {new_status}. Must be active, paused, or ended.",
            )

        # Map string status to SessionStatus constant
        status_map = {
            "active": SessionStatus.ACTIVE,
            "paused": SessionStatus.PAUSED,
            "ended": SessionStatus.CLOSED,
        }
        target = status_map[new_status]

        result = await self.transition(session_id, target)
        return {
            "session_id": session_id,
            "status": result.status,
            "version": result.version,
            "updated_at": result.started_at.isoformat() if result.started_at else None,
        }


# Module-level singleton
session_engine = SessionEngine()
