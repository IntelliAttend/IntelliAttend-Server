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
from app.core.tenancy.repository import scope_select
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
        smartboard_id: str | None = None,
        institution_id: str | None = None,
    ) -> SessionHandle:
        """Create a new session in PostgreSQL with status=PREPARING.

        Returns a SessionHandle with all session metadata.
        Does NOT write to Redis — RuntimeStateManager handles that.
        """
        from app.core.session_id import generate_deterministic_session_id

        session_id = generate_deterministic_session_id(
            slot_id=str(slot_id) if slot_id else None,
            section_id=section_id,
            smartboard_id=smartboard_id,
        )

        now = datetime.now(UTC)
        if not institution_id:
            from app.core.tenancy.context import get_tenant_context
            _ctx = get_tenant_context()
            if _ctx:
                institution_id = _ctx.tenant_id
        data = {
            "id": session_id,
            "institution_id": institution_id,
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
            "board_id": smartboard_id,
        }

        session = await self._repo.create_or_reopen(data)
        logger.info(
            "SessionManager: created session %s (faculty=%s, section=%s, status=%s)",
            session_id,
            faculty_id,
            section_id,
            SessionStatus.PREPARING,
        )
        return SessionHandle.from_model(session)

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

        # Idempotent transition: if already in the target state, no-op. This is
        # safe when a shared lab-room board re-ignites a session that another
        # board already activated — we must NOT re-transition (or purge) it.
        if session.status == target_status:
            return SessionHandle.from_model(session)

        SessionStatus.assert_can_transition(session.status, target_status)

        session.version += 1
        session.status = target_status
        # Store timezone-aware UTC timestamps.
        # DB columns are TIMESTAMP WITH TIME ZONE — asyncpg handles tz-aware
        # values correctly and PostgreSQL converts to session timezone (IST).
        if target_status == SessionStatus.CLOSED:
            session.ended_at = datetime.now(UTC)
            session.board_id = None  # Clear binding — no longer active on any board
        elif target_status == SessionStatus.ACTIVE and session.started_at is None:
            session.started_at = datetime.now(UTC)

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
        Idempotent: if session is already CLOSED, returns the current handle.
        """
        session = await self._repo.get_by_id(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "SESSION_NOT_FOUND", "message": "Session not found."},
            )

        # Idempotent: already closed — return immediately
        if session.status == SessionStatus.CLOSED:
            logger.info("Session %s already CLOSED — returning current handle", session_id)
            return SessionHandle.from_model(session)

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

        # Capture board_id before transition() clears it on the ORM object
        board_id_to_cleanup = session.board_id

        handle = await self.transition(session_id, SessionStatus.CLOSED)

        # Cleanup Redis
        try:
            from app.services.runtime_state_store import runtime_state_store

            await runtime_state_store.cleanup_session(session_id)

            # Also clear the board:session binding so heartbeat stops returning stale data
            if board_id_to_cleanup:
                await runtime_state_store.remove_board_binding(board_id_to_cleanup)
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

        # Send WhatsApp attendance report (fire-and-forget, don't block response)
        try:
            import asyncio

            asyncio.create_task(self._send_whatsapp_report(handle))
        except Exception as e:
            logger.warning(
                "SessionManager: WhatsApp report schedule failed for %s: %s", session_id, e
            )

        # Broadcast session_ended WebSocket events so connected clients
        # (SmartBoard, faculty app, student app) are notified immediately.
        # Previously these events were only emitted by ActiveSessionsService
        # which is not called from the terminate path.
        try:
            from app.services.system.websocket_manager import manager

            ended_event = {
                "event": "session_ended",
                "session_id": session_id,
                "status": "completed",
                "timestamp": datetime.now(UTC).isoformat(),
            }

            # Broadcast to attendance room (students listening)
            await manager.broadcast_to_attendance(session_id, ended_event)

            # Broadcast to board room (SmartBoard)
            if board_id_to_cleanup:
                await manager.broadcast_to_board(board_id_to_cleanup, ended_event)

            # Broadcast to faculty room
            if handle.faculty_id:
                await manager.broadcast_to_faculty(handle.faculty_id, ended_event)

            # Broadcast attendance_closed to section room
            if handle.section_id:
                from app.services.system.broadcast_helper import build_section_event

                section_payload = build_section_event("attendance_closed")
                await manager.broadcast_to_section(handle.section_id, section_payload)

            logger.info("SessionManager: broadcast session_ended for %s", session_id)
        except Exception as ws_err:
            logger.warning("SessionManager: WS broadcast failed for %s: %s", session_id, ws_err)

        return handle

    async def _send_whatsapp_report(self, handle: "SessionHandle") -> None:
        """Send attendance report to WhatsApp group if mapping exists."""
        from app.core.config import settings

        if not settings.OPENWA_ENABLED:
            return

        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.whatsapp_group_mapping import WhatsAppGroupMapping

        factory = get_session_factory()
        async with factory() as db:
            result = await db.execute(
                scope_select(select(WhatsAppGroupMapping), WhatsAppGroupMapping).where(
                    WhatsAppGroupMapping.course_code == handle.course_code,
                    WhatsAppGroupMapping.section_id == handle.section_id,
                    WhatsAppGroupMapping.enabled == True,
                )
            )
            mapping = result.scalar_one_or_none()
            if not mapping:
                return

        # Count present/absent from attendance records
        from app.core.database import get_session_factory as _gsf
        from app.models.attendance_session import AttendanceRecord

        factory2 = _gsf()
        async with factory2 as db:
            from sqlalchemy import func

            present_result = await db.execute(
                select(func.count())
                .select_from(AttendanceRecord)
                .where(
                    AttendanceRecord.session_id == handle.id,
                    AttendanceRecord.status == "present",
                )
            )
            present_count = present_result.scalar() or 0

            # Get total enrolled students for this section
            from app.models.enrollment import Enrollment

            total_result = await db.execute(
                select(func.count())
                .select_from(Enrollment)
                .where(
                    Enrollment.section_id == handle.section_id,
                )
            )
            total_students = total_result.scalar() or 0

            # Get absent student names
            absent_names = []
            if total_students > present_count:
                from app.models.user import User

                enrolled_ids = await db.execute(
                    scope_select(select(Enrollment.student_id), Enrollment).where(
                        Enrollment.section_id == handle.section_id,
                    )
                )
                all_students = set(r[0] for r in enrolled_ids.fetchall())

                present_ids = await db.execute(
                    scope_select(select(AttendanceRecord.student_id), AttendanceRecord).where(
                        AttendanceRecord.session_id == handle.id,
                        AttendanceRecord.status == "present",
                    )
                )
                present_students = set(r[0] for r in present_ids.fetchall())

                absent_ids = all_students - present_students
                if absent_ids:
                    users_result = await db.execute(scope_select(select(User), User).where(User.id.in_(absent_ids)))
                    absent_names = [u.name for u in users_result.scalars().all()]

        # Fetch course name
        course_name = handle.course_code
        try:
            from app.models.department import Course

            async with _gsf() as db:
                course_result = await db.execute(
                    scope_select(select(Course), Course).where(Course.code == handle.course_code)
                )
                course = course_result.scalar_one_or_none()
                if course:
                    course_name = course.name
        except Exception:
            pass

        from app.services.whatsapp_service import send_attendance_report

        await send_attendance_report(
            group_jid=mapping.group_jid,
            course_code=handle.course_code,
            course_name=course_name,
            section_id=handle.section_id,
            room_id=handle.room_id or "N/A",
            total_students=total_students,
            present_count=present_count,
            absent_count=total_students - present_count,
            absent_names=absent_names if absent_names else None,
        )

    async def expire_stale_sessions(self) -> int:
        """Close ACTIVE/IGNITING sessions whose timetable slot has expired.

        Called by TaskSupervisor every 5 minutes.

        Three-pass approach:
        1. Close sessions from previous days (regardless of slot_id).
        2. Close sessions whose slot time has passed (slot-based expiry).
        3. Close same-day sessions past an absolute max-age (covers sessions
           with slot_id=NULL, e.g. ad-hoc sessions, that Pass 1/2 never expire).
        """
        closed_count = 0
        try:
            from datetime import UTC, datetime, timedelta

            from app.api.v1.session import _is_slot_current
            from app.core.config import settings
            from app.core.timekernel import context_clock

            # Tenant-local "today" from the IANA zone, never a fixed +05:30.
            # Background jobs must set the tenant context first; without one
            # they get the platform default timezone. The same clock supplies
            # "now" so a frozen test clock freezes every comparison here.
            clock = context_clock()
            now = clock.now_utc()
            today_local_date = clock.today()
            # Absolute max age: guards against sessions that slip past slot
            # checks (slot_id=NULL, fail-open validation, missing slot rows).
            max_age = timedelta(minutes=settings.ACTIVE_SESSION_MAX_AGE_MINUTES)

            # No limit — every cycle must see ALL active/igniting sessions,
            # otherwise a large backlog can starve the sweep (see 2026-09-17:
            # limit=50 left 10 expired sessions unscanned for a full cycle).
            active_sessions = await self._repo.find_many(filters={"status": SessionStatus.ACTIVE})
            igniting_sessions = await self._repo.find_many(
                filters={"status": SessionStatus.IGNITING}
            )

            # Off-service tenants are not swept by operational jobs. Their
            # sessions may be read only by an explicit offboarding/export job.
            # Sessions without a tenant (ad-hoc) keep the old max-age sweep.
            from app.core.tenancy.lifecycle_gate import live_tenant_ids

            tenant_ids = {
                getattr(row, "institution_id", None)
                for row in active_sessions + igniting_sessions
            } - {None}
            live_ids = await live_tenant_ids() if tenant_ids else None

            for session in active_sessions + igniting_sessions:
                session_tenant = getattr(session, "institution_id", None)
                if session_tenant is not None and live_ids is not None and session_tenant not in live_ids:
                    logger.debug(
                        "SessionManager: skipping stale sweep for off-service tenant session=%s",
                        session.id,
                    )
                    continue
                # Pass 1: Close sessions from previous days (covers slot_id=None too)
                created_at = getattr(session, "created_at", None)
                if created_at:
                    # Ensure timezone-aware UTC for comparison
                    created_utc = (
                        created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
                    )
                    # Tenant-local date of creation
                    created_local_date = clock.local_date(created_utc)
                    if created_local_date < today_local_date:
                        logger.info(
                            "SessionManager: auto-closing stale session %s from %s (today local=%s)",
                            session.id,
                            created_local_date,
                            today_local_date,
                        )
                        try:
                            await self.end_session(session.id, force=True)
                            closed_count += 1
                        except Exception as e:
                            logger.warning(
                                "SessionManager: failed to close session %s: %s", session.id, e
                            )
                        continue

                # Pass 2: Slot-based expiry (slot time has passed — no grace period)
                slot_id = getattr(session, "slot_id", None)
                if slot_id and not await _is_slot_current(slot_id, grace_minutes=0):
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
                    continue

                # Pass 3: Absolute max-age fallback (same-day, no slot, or
                # slot check that failed open). Uses started_at when present,
                # otherwise created_at.
                started_at = getattr(session, "started_at", None) or created_at
                if started_at:
                    started_utc = (
                        started_at if started_at.tzinfo else started_at.replace(tzinfo=UTC)
                    )
                    if now - started_utc > max_age:
                        logger.info(
                            "SessionManager: auto-closing session %s (status=%s, no slot, >%dmin old)",
                            session.id,
                            session.status,
                            settings.ACTIVE_SESSION_MAX_AGE_MINUTES,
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
            stmt = scope_select(select(AttendanceRecord), AttendanceRecord).where(
                AttendanceRecord.session_id == session_id,
                AttendanceRecord.student_id == student_id,
            )
            result = await db.execute(stmt)
            record = result.scalar_one_or_none()

            old_status = record.status if record else "none"

            if record:
                record.status = new_status
                record.scanned_at = datetime.now(UTC)
            else:
                from app.core.tenancy.repository import stamp_if_context

            record = AttendanceRecord(
                    session_id=session_id,
                    student_id=student_id,
                    status=new_status,
                    confidence_score=1.0,
                    device_id=f"CORRECTION_{admin_id}",
                    scanned_at=datetime.now(UTC),
                )
            stamp_if_context(record)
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
                        .where(
                            Enrollment.section_id == section_id,
                            Enrollment.course_code == subject_id,
                            Enrollment.status == "active",
                        )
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
            from app.services.board.smartboard_service import SmartBoardService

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
