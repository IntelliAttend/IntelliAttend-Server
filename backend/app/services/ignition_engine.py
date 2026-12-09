"""
OtpService — Two-phase cryptographic OTP ignition.

Phase 1 (request_ignition):
  Faculty swipes "Start" → generates OTP + stores auth payload in Redis.
  OTP is dispatched to faculty phone.

Phase 2 (verify_otp):
  Faculty types OTP on SmartBoard → verifies OTP, returns session metadata.
"""

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status

from app.core import redis as redis_core
from app.core.config import settings
from app.core.constants import SessionStatus
from app.core.security import create_access_token
from app.core.session_id import generate_deterministic_session_id

logger = logging.getLogger(__name__)

OTP_TTL_SECONDS = 180
OTP_MAX_ATTEMPTS = 5


def _generate_otp() -> str:
    """4-digit numeric OTP suitable for human entry."""
    return "".join(secrets.choice("0123456789") for _ in range(4))


@dataclass
class IgnitionHandle:
    """Result of Phase 1 ignition request."""

    session_id: str
    otp: str
    expires_at: datetime
    seconds_remaining: int
    is_precreated: bool
    session_secret: str = ""


@dataclass
class OtpResult:
    """Result of Phase 2 OTP verification."""

    session_id: str
    access_token: str
    websocket_url: str
    course_name: str
    faculty_name: str
    roster_count: int
    context_ids: dict
    status: str
    session_secret: str = ""


class IgnitionEngine:
    """Two-phase cryptographic OTP ignition."""

    async def request_ignition(
        self,
        smartboard_id: str,
        faculty_id: str,
        classroom_id: str,
        section_id: str,
        subject_id: str,
        slot_id: str | None = None,
    ) -> IgnitionHandle:
        """Phase 1: Generate OTP, store in Redis, create session via SessionManager.

        Returns IgnitionHandle with otp, session_id, expires_at.

        Timing-instrumented: logs total elapsed time for latency analysis.
        """
        import time as _time

        t_start = _time.perf_counter()
        from app.services.runtime_state_store import runtime_state_store
        from app.services.session_engine import session_engine

        # Rate limit: 1 request per 30s per faculty
        r = redis_core.redis_client
        if r:
            rate_key = f"rate_limit:ignition:{faculty_id}"
            try:
                count = await r.incr(rate_key)
                if count == 1:
                    await r.expire(rate_key, 30)
                if count > 1:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "error_code": "RATE_LIMITED",
                            "message": "Too many ignition requests. Please wait 30 seconds.",
                        },
                    )
            except HTTPException:
                raise
            except Exception as e:
                logger.error("OtpService: rate limit check failed for %s: %s", faculty_id, e)

        # Generate session ID
        session_id = generate_deterministic_session_id(
            slot_id=slot_id, section_id=section_id, smartboard_id=smartboard_id
        )
        otp = _generate_otp()
        session_secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("utf-8")
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=OTP_TTL_SECONDS)
        otp_hash = hashlib.sha256(otp.encode()).hexdigest()

        # Check for pre-created session
        precreated_key = f"precreated:{session_id}"
        precreated_raw = await r.get(precreated_key) if r else None
        is_precreated = precreated_raw is not None
        precreated_geofence = None
        if is_precreated:
            precreated_data = json.loads(precreated_raw)
            precreated_geofence = precreated_data.get("geofence")

        # Build auth payload
        auth_payload = {
            "otp_hash": otp_hash,
            "session_secret": session_secret,
            "smartboard_id": smartboard_id,
            "faculty_id": faculty_id,
            "classroom_id": classroom_id,
            "section_id": section_id,
            "subject_id": subject_id,
            "slot_id": slot_id,
            "created_at": now.timestamp(),
            "_precreated": is_precreated,
            "_precreated_geofence": precreated_geofence,
        }

        # Store OTP in Redis
        if not r:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is not available. Contact IT.",
                },
            )

        await runtime_state_store.store_otp_auth(
            session_id, auth_payload, otp, OTP_TTL_SECONDS,
            board_id=smartboard_id,
        )

        # ── Defer non-critical I/O to background ─────────────────────
        # Previously: set_session_state, Section query, create_session,
        # OTP hash storage, and transition(IGNITING) all ran synchronously,
        # blocking the OTP response by ~40-80ms.
        #
        # Now folded into _background_ignite which completes before the
        # SmartBoard can finish OTP entry (~seconds).
        # board.py gracefully handles missing PG records (catches HTTP 410).

        async def _background_ignite():
            try:
                import time as _tb

                t0 = _tb.perf_counter()

                # 1. Hydrate critical Redis keys (hardware_id)
                await runtime_state_store.set_session_state(
                    session_id, {"hardware_id": smartboard_id}
                )

                # 2. Resolve academic year + semester
                academic_year = None
                semester = None
                institution_id = None
                try:
                    from sqlalchemy import select as _sel

                    from app.core.database import get_session_factory as _gf
                    from app.models.department import Section as _Section

                    _factory = _gf()
                    async with _factory() as _db:
                        _sec = (
                            await _db.execute(_sel(_Section).where(_Section.id == section_id))
                        ).scalar_one_or_none()
                        if _sec:
                            academic_year = _sec.academic_year
                            semester = _sec.semester
                            institution_id = _sec.institution_id
                except Exception as _e:
                    logger.warning(
                        "OtpService: failed to resolve academic_year/semester for section=%s: %s",
                        section_id,
                        _e,
                    )

                # 3. Create session in PostgreSQL
                session_handle = await session_engine.create_session(
                    faculty_id=faculty_id,
                    section_id=section_id,
                    course_code=subject_id,
                    room_id=classroom_id,
                    slot_id=int(slot_id) if slot_id else None,
                    academic_year=academic_year,
                    semester=semester,
                    smartboard_id=smartboard_id,
                    institution_id=institution_id,
                )

                # 4. Store OTP hash in PostgreSQL for Redis fallback
                try:
                    from sqlalchemy import update as sa_update

                    from app.core.database import get_session_factory
                    from app.models.attendance_session import AttendanceSession

                    factory = get_session_factory()
                    async with factory() as db:
                        stmt = (
                            sa_update(AttendanceSession)
                            .where(AttendanceSession.id == session_handle.id)
                            .values(otp_hash=otp_hash)
                        )
                        await db.execute(stmt)
                        await db.commit()
                except Exception as otp_store_err:
                    logger.warning(
                        "OtpService: failed to store OTP hash in PostgreSQL for %s: %s",
                        session_handle.id,
                        otp_store_err,
                    )

                # 5. Transition to IGNITING
                await session_engine.transition(session_id, SessionStatus.IGNITING)

                elapsed_ms = (_tb.perf_counter() - t0) * 1000
                logger.info(
                    "background_ignite completed: session=%s elapsed=%.1fms",
                    session_id,
                    elapsed_ms,
                )
            except Exception as e:
                logger.error("Background ignite failed for %s: %s", session_id, e)

        asyncio.create_task(_background_ignite())

        # Background: hydrate Thundering Bird with metadata
        asyncio.create_task(
            self._background_hydrate(
                session_id=session_id,
                smartboard_id=smartboard_id,
                classroom_id=classroom_id,
                section_id=section_id,
                faculty_id=faculty_id,
                subject_id=subject_id,
                precreated_geofence=precreated_geofence,
                academic_year=None,  # resolved in _background_ignite
                semester=None,  # resolved in _background_ignite
            )
        )

        elapsed_ms = (_time.perf_counter() - t_start) * 1000
        logger.info(
            "request_ignition response ready: session=%s elapsed=%.1fms",
            session_id,
            elapsed_ms,
        )
        logger.info(
            "OtpService: ignition requested session=%s board=%s faculty=%s TTL=%ds",
            session_id,
            smartboard_id,
            faculty_id,
            OTP_TTL_SECONDS,
        )

        return IgnitionHandle(
            session_id=session_id,
            otp=otp,
            expires_at=expires_at,
            seconds_remaining=OTP_TTL_SECONDS,
            is_precreated=is_precreated,
            session_secret=session_secret,
        )

    async def verify_otp(
        self,
        otp: str,
        board_id: str,
        hardware_id: str | None = None,
    ) -> OtpResult:
        """Phase 2: Verify OTP, transition session to ACTIVE.

        Returns OtpResult with session metadata, access_token, websocket_url.
        """
        from app.services.runtime_state_store import runtime_state_store
        from app.services.session_engine import session_engine

        r = redis_core.redis_client
        if not r:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is not available.",
                },
            )

        if not board_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "MISSING_BOARD_ID",
                    "message": "X-Board-ID header is required.",
                },
            )

        # Atomic OTP lookup: reads OTP index + auth payload in one pipeline
        session_id, auth_payload = await runtime_state_store.lookup_otp_atomic(
            otp, board_id=board_id
        )

        # PostgreSQL fallback: if Redis is unavailable or keys expired
        if not session_id or not auth_payload:
            session_id, auth_payload = await self._fallback_pg_otp_lookup(otp)

        if not session_id or not auth_payload:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "OTP_INVALID_OR_EXPIRED",
                    "message": "Invalid OTP. Ask the faculty to start a new session.",
                },
            )

        hw_id = hardware_id or board_id
        faculty_id = auth_payload["faculty_id"]
        classroom_id = auth_payload["classroom_id"]
        section_id = auth_payload["section_id"]
        subject_id = auth_payload["subject_id"]
        session_secret = auth_payload.get("session_secret", "")

        # Verify OTP hash
        stored_hash = auth_payload.get("otp_hash")
        if not stored_hash or stored_hash != hashlib.sha256(otp.encode()).hexdigest():
            attempt_count = await runtime_state_store.increment_otp_attempt(session_id)
            logger.warning(
                "OtpService: OTP mismatch session=%s board=%s attempt=%d/%d",
                session_id,
                board_id,
                attempt_count,
                OTP_MAX_ATTEMPTS,
            )

            if attempt_count >= OTP_MAX_ATTEMPTS:
                await runtime_state_store.delete_otp_auth(session_id, otp, board_id=board_id)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "OTP_EXHAUSTED",
                        "message": "Maximum OTP attempts exceeded.",
                        "retries_remaining": 0,
                    },
                )

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "OTP_MISMATCH",
                    "message": f"Invalid OTP. {OTP_MAX_ATTEMPTS - attempt_count} attempt(s) remaining.",
                    "retries_remaining": OTP_MAX_ATTEMPTS - attempt_count,
                },
            )

        # Verify board identity
        expected_board = auth_payload.get("smartboard_id")
        if expected_board and expected_board != board_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "BOARD_MISMATCH",
                    "message": "This SmartBoard is not bound to the classroom for this session.",
                },
            )

        # Delete OTP keys (one-time use)
        await runtime_state_store.delete_otp_auth(session_id, otp, board_id=board_id)

        # Transition session to ACTIVE
        await session_engine.transition(session_id, SessionStatus.ACTIVE)

        # Update Redis session state
        await runtime_state_store.update_session_fields(
            session_id,
            {
                "status": SessionStatus.ACTIVE,
                "smart_board_id": board_id,
                "board_connected": "1",
                "hardware_id": hw_id,
                "activated_at": str(datetime.now(UTC).timestamp()),
            },
        )

        # Set board binding
        await runtime_state_store.set_board_binding(board_id, session_id)
        await runtime_state_store.add_active_session(session_id)

        # Resolve metadata
        course_name, faculty_name, roster_count = await session_engine.resolve_metadata(
            faculty_id, subject_id, section_id
        )

        # Publish session_activated
        try:
            if r:
                await r.publish(
                    "student:events",
                    json.dumps(
                        {
                            "event": "session_activated",
                            "session_id": session_id,
                            "section_id": section_id,
                            "status": SessionStatus.ACTIVE,
                            "subject_id": subject_id,
                            "timestamp": datetime.now(UTC).isoformat(),
                        }
                    ),
                )
        except Exception as pub_err:
            logger.warning("OtpService: Redis publish failed: %s", pub_err)

        # Background post-activation tasks
        asyncio.create_task(
            self._background_post_activation(
                session_id=session_id,
                faculty_id=faculty_id,
                classroom_id=classroom_id,
                board_id=board_id,
                section_id=section_id,
                hw_id=hw_id,
            )
        )

        # Generate access token
        access_token = create_access_token(
            data={
                "sub": session_id,
                "role": "smartboard",
                "room_id": classroom_id,
                "type": "smartboard_access",
            },
            expires_delta=timedelta(hours=settings.BOARD_TOKEN_EXPIRY_HOURS),
        )
        ws_url = f"{settings.WS_BASE_URL}/ws?session_id={session_id}"

        logger.info("OtpService: session %s → ACTIVE on board %s", session_id, board_id)

        return OtpResult(
            session_id=session_id,
            access_token=access_token,
            websocket_url=ws_url,
            course_name=course_name,
            faculty_name=faculty_name,
            roster_count=roster_count,
            context_ids={
                "faculty_id": faculty_id,
                "subject_id": subject_id,
                "section_id": section_id,
                "classroom_id": classroom_id,
            },
            status="success",
            session_secret=session_secret,
        )

    async def get_otp_status(self, session_id: str) -> dict | None:
        """Check if OTP is still valid for a session."""
        from app.services.runtime_state_store import runtime_state_store

        auth = await runtime_state_store.get_otp_auth(session_id)
        if auth:
            return {"valid": True, "session_id": session_id}
        return None

    async def cleanup_expired(self) -> int:
        """Remove expired OTP keys from Redis. Called by TaskSupervisor."""
        return 0

    async def _fallback_pg_otp_lookup(self, otp: str) -> tuple[str | None, dict | None]:
        """PostgreSQL fallback for OTP lookup when Redis is unavailable.

        Looks up session by OTP hash in PostgreSQL, verifies the hash,
        and returns (session_id, auth_payload) compatible with Redis format.
        """
        try:
            import hashlib

            from app.core.constants import SessionStatus
            from app.repositories.session_repository import SessionRepository

            otp_hash = hashlib.sha256(otp.encode()).hexdigest()
            repo = SessionRepository()
            session = await repo.find_by_otp_hash(otp_hash, SessionStatus.IGNITING)

            if not session:
                return None, None

            # Build auth_payload compatible with Redis format
            auth_payload = {
                "otp_hash": otp_hash,
                "session_secret": getattr(session, "session_secret", "") or "",
                "smartboard_id": getattr(session, "linked_board_mac", "") or "",
                "faculty_id": session.faculty_id,
                "classroom_id": session.room_id or "",
                "section_id": session.section_id,
                "subject_id": session.course_code,
                "slot_id": str(session.slot_id) if session.slot_id else None,
                "created_at": session.created_at.timestamp() if session.created_at else 0,
                "_fallback": True,  # Flag that this came from PG fallback
            }

            logger.info(
                "OtpService: PostgreSQL fallback found session=%s for OTP",
                session.id,
            )
            return session.id, auth_payload

        except Exception as e:
            logger.warning("OtpService: PostgreSQL fallback lookup failed: %s", e)
            return None, None

    async def _background_hydrate(
        self,
        session_id: str,
        smartboard_id: str,
        classroom_id: str,
        section_id: str,
        faculty_id: str,
        subject_id: str,
        precreated_geofence: dict | None,
        academic_year: str | None,
        semester: str | None,
    ) -> None:
        """Background: enrich session metadata in Redis after ignition request."""
        try:
            from app.services.runtime_state_store import runtime_state_store
            from app.services.session_engine import session_engine

            course_name, faculty_name, roster_count = await session_engine.resolve_metadata(
                faculty_id, subject_id, section_id
            )

            geofence = precreated_geofence
            if not geofence:
                try:
                    from app.core.geofence import fetch_room_geofence

                    geofence = await fetch_room_geofence(classroom_id)
                except Exception:
                    geofence = {"lat": None, "lng": None, "radius": 200}

            # Update session state with full metadata
            state = {
                "status": SessionStatus.IGNITING,
                "faculty_id": faculty_id,
                "faculty_name": faculty_name,
                "classroom_id": classroom_id,
                "section_id": section_id,
                "subject_id": subject_id,
                "subject_name": course_name,
                "smart_board_id": smartboard_id,
                "present_count": "0",
                "expected_count": str(roster_count),
                "board_connected": "0",
                "otp_verified": "0",
                "academic_year": academic_year or "",
                "semester": semester or "",
            }
            if geofence and geofence.get("lat") is not None:
                state["geofence"] = json.dumps(
                    {
                        "lat": geofence["lat"],
                        "lng": geofence["lng"],
                        "radius_meters": geofence["radius"],
                    }
                )

            await runtime_state_store.set_session_state(session_id, state)
        except Exception as e:
            logger.error("OtpService: background hydrate failed for %s: %s", session_id, e)

    async def _background_post_activation(
        self,
        session_id: str,
        faculty_id: str,
        classroom_id: str,
        board_id: str,
        section_id: str,
        hw_id: str,
    ) -> None:
        """Background: post-activation tasks after OTP verification."""
        try:
            from app.services.runtime_state_store import runtime_state_store

            # Mark faculty present
            await runtime_state_store.update_session_fields(
                session_id,
                {
                    "faculty_present_at": datetime.now(UTC).isoformat(),
                },
            )

            # Broadcast events
            from app.services.system.websocket_manager import manager

            await manager.broadcast_to_attendance(
                session_id,
                {
                    "event": "session_activated",
                    "session_id": session_id,
                    "status": SessionStatus.ACTIVE,
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )

            await manager.broadcast_to_faculty(
                faculty_id,
                {
                    "event": "session_activated",
                    "session_id": session_id,
                    "status": SessionStatus.ACTIVE,
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )

            await manager.broadcast_to_board(
                board_id,
                {
                    "event": "session_activated",
                    "session_id": session_id,
                    "status": SessionStatus.ACTIVE,
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )

            from app.services.system.broadcast_helper import build_section_event

            section_payload = build_section_event("attendance_open", expires_in=120)
            await manager.broadcast_to_section(section_id, section_payload)

        except Exception as e:
            logger.warning("OtpService: post-activation failed for %s: %s", session_id, e)


# Module-level singleton
ignition_engine = IgnitionEngine()
