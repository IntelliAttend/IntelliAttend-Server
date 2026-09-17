"""
Ignition Service — Two-Phase Cryptographic Session Ignition.

Phase 1 (request_ignition):
  Faculty swipes "Start" → Titan generates OTP + session_secret,
  atomically stores both in Thundering Bird (Redis) with 120s TTL.
  OTP is dispatched to faculty phone; session_id is returned to Sentinel.

Phase 2 (activate_session):
  Faculty types OTP on Sentinel → Titan checks Thundering Bird.
  If OTP matches: returns session_secret in HTTP 200, fires background
  tasks to mark faculty present, hydrate session state, and update
  ActiveSessions in PostgreSQL.
  If OTP mismatches: deletes the key, returns 401.
"""

import hashlib
import json
import logging
import secrets
import time
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status

from app.core import redis as redis_core
from app.core.config import settings
from app.core.constants import SessionStatus
from app.core.geofence import fetch_room_geofence
from app.core.security import create_access_token
from app.core.session_id import generate_deterministic_session_id

logger = logging.getLogger(__name__)

SESSION_AUTH_PREFIX = "session_auth:"
OTP_INDEX_PREFIX = "session_auth:otp:"
SESSION_AUTH_TTL_SECONDS = 180
OTP_ATTEMPT_PREFIX = "otp_attempt:"
OTP_MAX_ATTEMPTS = 5


def _generate_otp() -> str:
    """4-digit numeric OTP suitable for human entry."""
    return "".join(secrets.choice("0123456789") for _ in range(4))


def _auth_key(session_id: str) -> str:
    return f"{SESSION_AUTH_PREFIX}{session_id}"


def _otp_index_key(otp: str) -> str:
    return f"{OTP_INDEX_PREFIX}{otp}"


class IgnitionService:
    """
    Orchestrates the Two-Phase Cryptographic Ignition.
    """

    @staticmethod
    async def activate_stored_session(
        session_id: str,
        faculty_id: str,
        force: bool = False,
    ) -> dict:
        """
        Transition a stored PREPARING session to IGNITING.

        Called by the standalone POST /api/v1/start-session endpoint
        when the Faculty Mobile App recovers a session in PREPARING state.

        1. Looks up the session in PostgreSQL
        2. If PREPARING → transitions to IGNITING with a fresh OTP
        3. If IGNITING/ACTIVE → returns as-is (idempotent)
        4. If CLOSED → re-ignites only if force=True

        Returns the same response shape as request_ignition() for mobile compatibility.
        """
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceSession

        factory = get_session_factory()
        async with factory() as db:
            stmt = select(AttendanceSession).where(AttendanceSession.id == session_id)
            result = await db.execute(stmt)
            session_record = result.scalar_one_or_none()

        if not session_record:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error_code": "SESSION_NOT_FOUND",
                    "message": "Session not found. Please start a new session.",
                },
            )

        if session_record.faculty_id != faculty_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "SESSION_OWNERSHIP_MISMATCH",
                    "message": "This session does not belong to the authenticated faculty.",
                },
            )

        current_status = session_record.status

        if current_status == SessionStatus.ACTIVE:
            # Already active — return OTP-less response
            now = datetime.now(UTC)
            return {
                "session_id": session_id,
                "state": SessionStatus.ACTIVE,
                "version": 1,
                "server_time": now.isoformat(),
                "otp": "000000",
                "expires_at": (now + timedelta(seconds=180)).isoformat(),
                "seconds_remaining": 0,
            }

        if current_status == SessionStatus.CLOSED and not force:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "SESSION_TERMINATED",
                    "message": "Session was already ended. Please start a new session.",
                },
            )

        # Generate fresh OTP for the session
        otp = _generate_otp()
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=SESSION_AUTH_TTL_SECONDS)
        otp_hash = hashlib.sha256(otp.encode()).hexdigest()

        # Build auth payload from the stored session data
        auth_payload = {
            "otp_hash": otp_hash,
            "faculty_id": session_record.faculty_id,
            "section_id": session_record.section_id,
            "subject_id": session_record.course_code or session_record.section_id,
            "classroom_id": session_record.room_id or "",
            "slot_id": session_record.slot_id,
            "smartboard_id": "",
            "created_at": now.timestamp(),
            "_precreated": False,
        }

        redis_client = redis_core.redis_client
        if redis_client:
            try:
                pipe = redis_client.pipeline()
                pipe.set(
                    _auth_key(session_id), json.dumps(auth_payload), ex=SESSION_AUTH_TTL_SECONDS
                )
                pipe.set(_otp_index_key(otp), session_id, ex=SESSION_AUTH_TTL_SECONDS)
                await pipe.execute()
                logger.info(
                    "OTP re-generated for stored session=%s faculty=%s",
                    session_id,
                    faculty_id,
                )
            except Exception as e:
                logger.error("Failed to store OTP for session %s: %s", session_id, e)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "error_code": "CACHE_UNAVAILABLE",
                        "message": "Failed to generate OTP. Please try again.",
                    },
                )
        else:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache unavailable. Contact IT.",
                },
            )

        # Update PostgreSQL status to IGNITING
        try:
            await _pg_upsert_session(
                session_id,
                {
                    "session_id": session_id,
                    "subject_id": session_record.course_code or session_record.section_id,
                    "section_id": session_record.section_id,
                    "faculty_id": session_record.faculty_id,
                    "room_id": session_record.room_id,
                    "slot_id": session_record.slot_id,
                    "status": SessionStatus.IGNITING,
                },
            )

            # Update Redis state:state:{section_id} to IGNITING
            section_id = session_record.section_id
            if redis_client and section_id:
                await redis_client.set(
                    f"session:state:{section_id}",
                    json.dumps(
                        {
                            "state": SessionStatus.IGNITING,
                            "session_id": session_id,
                            "event": "session_igniting",
                            "version": int(now.timestamp() * 1000),
                        }
                    ),
                    ex=7200,
                )

            logger.info(
                "Stored session %s transitioned to IGNITING (force=%s)",
                session_id,
                force,
            )
        except Exception as e:
            logger.error("Failed to update session %s to IGNITING: %s", session_id, e)

        seconds_remaining = SESSION_AUTH_TTL_SECONDS
        return {
            "session_id": session_id,
            "state": SessionStatus.IGNITING,
            "version": 1,
            "server_time": now.isoformat(),
            "otp": otp,
            "expires_at": expires_at.isoformat(),
            "seconds_remaining": seconds_remaining,
        }

    @staticmethod
    async def request_ignition(
        smartboard_id: str,
        faculty_id: str,
        classroom_id: str,
        section_id: str,
        subject_id: str,
        slot_id: str | None = None,
    ) -> dict:
        """
        Phase 1: Faculty requests ignition via phone.

        Generates OTP + session_secret, stores atomically in Thundering Bird.
        OTP is dispatched to faculty phone; session_id is returned for Sentinel
        to begin listening.

        When slot_id is provided (scheduled class), the session_id is derived
        deterministically from slot_id + date — matching the SmartBoard preflight
        derivation.  When slot_id is absent (adhoc class), the session_id is
        derived from section_id + smartboard_id + date.

        Rate-limited to 1 request per 30 seconds per faculty_id (Redis INCR).
        """
        t_ignition_start = __import__("time").perf_counter()

        # Rate limit: 1 request per 30s per faculty
        if redis_core.redis_client:
            rate_key = f"rate_limit:ignition:{faculty_id}"
            try:
                count = await redis_core.redis_client.incr(rate_key)
                if count == 1:
                    await redis_core.redis_client.expire(rate_key, 30)
                if count > 1:
                    logger.warning("Rate limit hit for ignition: faculty=%s", faculty_id)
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
                logger.error("Rate limit check failed for %s: %s", faculty_id, e)

        session_id = generate_deterministic_session_id(
            slot_id=slot_id,
            section_id=section_id,
            smartboard_id=smartboard_id,
        )
        otp = _generate_otp()
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=SESSION_AUTH_TTL_SECONDS)

        # ── Check for pre-created session ────────────────────────────────
        # If WarmingService already pre-created this session from the timetable,
        # the PostgreSQL doc + Redis caches (roster, devices) exist. We still
        # generate half1 here at ignition time — it is NEVER pre-generated.
        precreated_key = f"precreated:{session_id}"
        precreated_raw = (
            await redis_core.redis_client.get(precreated_key) if redis_core.redis_client else None
        )
        is_precreated = precreated_raw is not None

        # Extract geofence from precreated data if available
        precreated_geofence = None
        if is_precreated:
            precreated_data = json.loads(precreated_raw)  # type: ignore[arg-type]
            precreated_geofence = precreated_data.get("geofence")
            logger.info(
                "Pre-created session detected: %s (half1 generated at ignition)",
                session_id,
            )

        otp_hash = hashlib.sha256(otp.encode()).hexdigest()
        auth_payload = {
            "otp_hash": otp_hash,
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

        if not redis_core.redis_client:
            logger.error("Thundering Bird unavailable — ignition rejected for %s", session_id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is not available. Contact IT.",
                },
            )

        try:
            pipe = redis_core.redis_client.pipeline()
            pipe.set(_auth_key(session_id), json.dumps(auth_payload), ex=SESSION_AUTH_TTL_SECONDS)
            pipe.set(_otp_index_key(otp), session_id, ex=SESSION_AUTH_TTL_SECONDS)
            await pipe.execute()
            logger.info(
                "Ignition requested: session=%s board=%s faculty=%s TTL=%ds (precreated=%s)",
                session_id,
                smartboard_id,
                faculty_id,
                SESSION_AUTH_TTL_SECONDS,
                is_precreated,
            )
        except Exception as e:
            logger.error("Thundering Bird write failed for ignition %s: %s", session_id, e)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is temporarily unavailable. Please try again.",
                },
            )

        # ── Defer critical hydration + metadata to background ─────────
        # Previously these ran synchronously, blocking the OTP response by
        # ~40-80ms.  They are now folded into _instant_activation() which
        # completes before the SmartBoard can finish OTP entry (~seconds).

        async def _instant_activation():
            try:
                t0 = __import__("time").perf_counter()

                # 1. Critical Redis hydration (prevents student-scan race)
                await _hydrate_critical_redis(
                    session_id=session_id,
                    hardware_id=smartboard_id,
                )

                # 2. Resolve academic_year + semester from Section
                academic_year = None
                semester = None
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
                except Exception as _e:
                    logger.warning(
                        "Failed to resolve academic_year/semester for section=%s: %s",
                        section_id,
                        _e,
                    )

                # 3. Resolve human-readable metadata (course, faculty, roster)
                course_name, faculty_name, roster_count = await _resolve_session_metadata(
                    faculty_id=faculty_id,
                    subject_id=subject_id,
                    section_id=section_id,
                )

                # 4. Enrich Redis with roster + geofence
                geofence = precreated_geofence
                if not geofence:
                    geofence = await fetch_room_geofence(classroom_id)

                # 1. Enrich Thundering Bird (Redis) with roster, devices, geofence
                # Hardware_id and sid_hash were already set synchronously.
                await _hydrate_thundering_bird(
                    session_id=session_id,
                    hardware_id=smartboard_id,
                    classroom_id=classroom_id,
                    section_id=section_id,
                    expected_count=roster_count,
                    geofence=geofence,
                )

                # Option A: status=igniting → students see "Warming up sensors..."
                # Phase 2 (OTP verification) will transition to ACTIVE and broadcast.
                # Resolve room_number from classroom for student display
                room_number = None
                try:
                    from app.core.doc_cache import get_cached_doc as _g

                    room_doc = await _g("classrooms", classroom_id)
                    if room_doc:
                        room_number = room_doc.get("room_number")
                except Exception as e:
                    logger.warning("Failed to resolve room_number for %s: %s", classroom_id, e)

                # --- Persist PREPARING in Redis for recoverability ---
                # This must exist before the IGNITING write so that any late-joining
                # client calling GET /session/current-state during the transition
                # window sees PREPARING instead of IDLE.
                from app.core.redis import redis_client as _r

                try:
                    await _r.set(  # type: ignore[union-attr]
                        f"session:state:{section_id}",
                        json.dumps(
                            {
                                "state": SessionStatus.PREPARING,
                                "session_id": session_id,
                                "event": "session_preparing",
                                "version": int(datetime.now(UTC).timestamp() * 1000),
                            }
                        ),
                        ex=7200,
                    )
                    logger.info(
                        "REDIS PREPARING persisted for session=%s section=%s",
                        session_id,
                        section_id,
                    )
                except Exception as e:
                    logger.warning("Failed to persist PREPARING in Redis: %s", e)

                logger.info(">>> STATE CHANGE: PREPARING -> IGNITING for session=%s", session_id)
                doc_data = {
                    "session_id": session_id,
                    "status": SessionStatus.IGNITING,
                    "faculty_id": faculty_id,
                    "faculty_name": faculty_name,
                    "classroom_id": classroom_id,
                    "room_id": classroom_id if not room_number else room_number,
                    "section_id": section_id,
                    "subject_id": subject_id,
                    "subject_name": course_name,
                    "smart_board_id": smartboard_id,
                    "present_count": 0,
                    "expected_count": roster_count,
                    "ignited_at": datetime.now(UTC).isoformat(),
                    "board_connected": False,
                    "otp_verified": False,
                    "otp_attempt_count": 0,
                    "slot_id": auth_payload.get("slot_id"),
                    "academic_year": academic_year,
                    "semester": semester,
                }

                if geofence.get("lat") is not None:
                    doc_data["geofence"] = {
                        "lat": geofence["lat"],
                        "lng": geofence["lng"],
                        "radius_meters": geofence["radius"],
                    }

                await _pg_upsert_session(session_id, doc_data)
                logger.info("PostgreSQL IGNITING set (Phase 1) for session %s", session_id)

                # Update session:state:{section_id} from PREPARING → IGNITING
                try:
                    await _r.set(  # type: ignore[union-attr]
                        f"session:state:{section_id}",
                        json.dumps(
                            {
                                "state": SessionStatus.IGNITING,
                                "session_id": session_id,
                                "event": "session_igniting",
                                "version": int(datetime.now(UTC).timestamp() * 1000),
                            }
                        ),
                        ex=7200,
                    )
                    logger.info(
                        "REDIS IGNITING persisted for session=%s section=%s", session_id, section_id
                    )
                except Exception as e:
                    logger.warning("Failed to persist IGNITING in Redis: %s", e)

                # NOTE: No Redis publish to "student:events" here.
                # Students must NOT be notified until OTP is verified on SmartBoard (Phase 2).
                # and Redis session_activated publish synchronously.

                elapsed_ms = (__import__("time").perf_counter() - t0) * 1000
                logger.info(
                    "instant_activation completed: session=%s elapsed=%.1fms",
                    session_id,
                    elapsed_ms,
                )

            except Exception as e:
                logger.error("Failed to perform instant activation for %s: %s", session_id, e)

        # Dispatch instant activation and OTP in background — response is immediate.
        asyncio_create_task = __import__("asyncio").create_task
        asyncio_create_task(_instant_activation())

        # The OTP is included for trusted same-process callers (e.g. the
        # /faculty/start_session bridge) that need to surface it back to the
        # faculty's own device. The public `/session/ignite` handler constructs
        # IgnitionResponse from named fields and never echoes `otp` on the wire.
        elapsed_ms = (__import__("time").perf_counter() - t_ignition_start) * 1000
        logger.info(
            "request_ignition response ready: session=%s elapsed=%.1fms",
            session_id,
            elapsed_ms,
        )
        return {
            "status": "otp_sent",
            "session_id": session_id,
            "otp": otp,
            "expires_at": expires_at,
            "message": "OTP sent to faculty device. Enter it on the SmartBoard to activate.",
        }

    @staticmethod
    async def activate_session(otp: str, board_id: str, hardware_id: str | None = None) -> dict:
        """Phase 2: SmartBoard submits the OTP the faculty typed in.

        Looks up the pending session via the OTP→session_id Redis index
        (the board doesn't know session_id). Verifies the OTP, derives the
        full session secret from `half1 + HMAC(hardware_id, half1)`, hydrates
        downstream state in the background, and returns the half1 + session
        metadata that the board needs to begin QR generation.

        The board's `idle_screen._deriveSecret` performs the symmetric
        derivation locally, so neither party transmits the full secret over
        the wire.

        Every OTP attempt is tracked:
          - On success: writes otp_verified/otp_verified_at to PostgreSQL,
            broadcasts otp_verified WebSocket event
          - On failure: increments otp_attempt_count, writes
            otp_last_attempt_at to PostgreSQL, broadcasts otp_failed
            WebSocket event. Keys preserved for retries until
            OTP_MAX_ATTEMPTS exhausted.

        Args:
            otp: 6-digit OTP from the faculty app.
            board_id: Canonical board identity (for MISMATCH check).
            hardware_id: Board-level unique key for half2 derivation.
                Uses board_id as fallback if not provided.
        """
        if not redis_core.redis_client:
            logger.error("Thundering Bird unavailable — cannot verify OTP")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is not available. Please try again.",
                },
            )

        if not board_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "MISSING_BOARD_ID",
                    "message": "X-Board-ID (or X-Device-ID) header is required for activation.",
                },
            )

        session_id_raw = await redis_core.redis_client.get(_otp_index_key(otp))
        if not session_id_raw:
            logger.warning("OTP lookup miss: board=%s", board_id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "OTP_INVALID_OR_EXPIRED",
                    "message": "Invalid OTP. Ask the faculty to start a new session.",
                },
            )

        session_id = (
            session_id_raw.decode() if isinstance(session_id_raw, bytes) else session_id_raw
        )

        raw = await redis_core.redis_client.get(_auth_key(session_id))
        if not raw:
            await redis_core.redis_client.delete(_otp_index_key(otp))
            logger.warning("Auth payload missing for session=%s", session_id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "SESSION_EXPIRED",
                    "message": "Session expired. Ask the faculty to start a new session.",
                },
            )

        auth_payload = json.loads(raw)

        hw_id = hardware_id or board_id
        faculty_id = auth_payload["faculty_id"]
        classroom_id = auth_payload["classroom_id"]
        section_id = auth_payload["section_id"]
        subject_id = auth_payload["subject_id"]

        # Defense in depth: re-verify the OTP from the payload. The index
        # match alone is not authoritative — a stale index key from a prior
        # session reuse could in theory survive past payload eviction.
        stored_hash = auth_payload.get("otp_hash")
        if not stored_hash or stored_hash != hashlib.sha256(otp.encode()).hexdigest():
            # Track this failure — increment Redis counter, write to PostgreSQL,
            # broadcast to faculty. Do NOT delete auth keys yet — allow retries.
            attempt_count = await _track_otp_failure(session_id, board_id, auth_payload)
            logger.warning(
                "OTP mismatch: session=%s board=%s attempt=%d/%d",
                session_id,
                board_id,
                attempt_count,
                OTP_MAX_ATTEMPTS,
            )

            if attempt_count >= OTP_MAX_ATTEMPTS:
                # Exhausted — delete keys, faculty must re-swipe
                await redis_core.redis_client.delete(_auth_key(session_id))
                await redis_core.redis_client.delete(_otp_index_key(otp))
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "error_code": "OTP_EXHAUSTED",
                        "message": "Maximum OTP attempts exceeded. Please start a new session.",
                        "retries_remaining": 0,
                        "max_attempts": OTP_MAX_ATTEMPTS,
                    },
                )

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "OTP_MISMATCH",
                    "message": f"Invalid OTP. {OTP_MAX_ATTEMPTS - attempt_count} attempt(s) remaining.",
                    "retries_remaining": OTP_MAX_ATTEMPTS - attempt_count,
                    "max_attempts": OTP_MAX_ATTEMPTS,
                },
            )

        # ── OTP Verified! ─────────────────────────────────────────────

        expected_board = auth_payload.get("smartboard_id")
        if expected_board and expected_board != board_id:
            logger.warning(
                "Board mismatch: session=%s expected=%s got=%s",
                session_id,
                expected_board,
                board_id,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "BOARD_MISMATCH",
                    "message": "This SmartBoard is not bound to the classroom for this session.",
                },
            )

        # One-time-use cleanup. Anything past this point is single-fire.
        pipe = redis_core.redis_client.pipeline()
        pipe.delete(_auth_key(session_id))
        pipe.delete(_otp_index_key(otp))
        await pipe.execute()

        logger.info(">>> P0: OTP VERIFIED for session=%s board=%s", session_id, board_id)
        await _mark_otp_verified(session_id, auth_payload)

        # Enrichment for the SmartBoard UI. These reads are best-effort.
        course_name, faculty_name, roster_count = await _resolve_session_metadata(
            faculty_id=faculty_id,
            subject_id=subject_id,
            section_id=section_id,
        )

        # This is the critical path — students see swipe-to-scan when
        # status becomes active. Must succeed before returning to SmartBoard.
        # Status is tracked in Redis session:{id} HSET; PostgreSQL removed.
        try:
            from app.core.redis import redis_client as _r

            if _r:
                # Guard: verify current state can transition to ACTIVE.
                # If already ACTIVE (e.g. stale key from a prior crash with the same
                # deterministic session_id), skip and freshen metadata below.
                current_status_raw = await _r.hget(f"session:{session_id}", "status")  # type: ignore
                if current_status_raw:
                    current_status = (
                        current_status_raw.decode()
                        if isinstance(current_status_raw, bytes)
                        else current_status_raw
                    )
                    if current_status != SessionStatus.ACTIVE:
                        SessionStatus.assert_can_transition(current_status, SessionStatus.ACTIVE)

                await _r.hset(  # type: ignore
                    f"session:{session_id}",
                    mapping={
                        "status": SessionStatus.ACTIVE,
                        "smart_board_id": board_id,
                        "board_connected": "1",
                        "qr_rendered": "1",
                        "activated_at": str(datetime.now(UTC).timestamp()),
                    },
                )
            logger.info("Session %s → ACTIVE (Phase 2) on SmartBoard %s", session_id, board_id)
            logger.info(">>> P0: SESSION ACTIVE for session=%s board=%s", session_id, board_id)
            logger.info(">>> STATE CHANGE: IGNITING -> ACTIVE for session=%s", session_id)
        except Exception as e:
            logger.error("Failed to set status=active for session %s: %s", session_id, e)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error_code": "ACTIVATION_FAILED",
                    "message": "Failed to activate session. Please retry.",
                },
            )

        # ── SYNCHRONOUS: Publish session_activated to Redis for SSE subscribers ──
        try:
            from app.core.redis import redis_client as _redis_c

            if _redis_c:
                payload = json.dumps(
                    {
                        "event": "session_activated",
                        "session_id": session_id,
                        "section_id": section_id,
                        "status": SessionStatus.ACTIVE,
                        "subject_id": subject_id,
                        "timestamp": datetime.now(UTC).isoformat(),
                    }
                )
                await _redis_c.publish("student:events", payload)
        except Exception as pub_err:
            logger.warning("Redis publish session_activated failed: %s", pub_err)

        # Mark status=active in Redis HSET for get_active_session() to find
        try:
            from app.core.redis import redis_client as _r

            if _r:
                await _r.hset(f"session:{session_id}", "status", SessionStatus.ACTIVE)  # type: ignore
        except Exception as e:
            logger.warning("Failed to set status=active in Redis: %s", e)

        # ── BACKGROUND: Non-critical tasks (faculty presence, Redis enrichment, WebSocket) ──
        async def _background_post_activation():
            try:
                await _mark_faculty_present(session_id, faculty_id, classroom_id)

                from app.core.redis import redis_client as _r

                if _r:
                    await _r.hset(f"session:{session_id}", "hardware_id", hw_id)  # type: ignore
                    await _r.set(
                        f"board:session:{board_id}",
                        json.dumps(
                            {
                                "session_id": session_id,
                                "status": SessionStatus.ACTIVE,
                                "section_id": section_id,
                                "course_code": subject_id,
                                "faculty_id": faculty_id,
                                "room_id": classroom_id,
                                "slot_id": auth_payload.get("slot_id"),
                            }
                        ),
                        ex=7200,
                    )

                    # Update session:state:{section_id} from IGNITING → ACTIVE
                    # so late-joining clients (REST / WS state sync) see ACTIVE immediately
                    try:
                        await _r.set(
                            f"session:state:{section_id}",
                            json.dumps(
                                {
                                    "state": SessionStatus.ACTIVE,
                                    "session_id": session_id,
                                    "event": "session_activated",
                                    "version": int(
                                        __import__("datetime").datetime.now(UTC).timestamp() * 1000
                                    ),
                                }
                            ),
                            ex=7200,
                        )
                        logger.info(
                            "REDIS ACTIVE persisted for session=%s section=%s",
                            session_id,
                            section_id,
                        )
                    except Exception as e:
                        logger.warning("Failed to persist ACTIVE in Redis: %s", e)

                from app.services.system.broadcast_helper import build_section_event
                from app.services.system.websocket_manager import manager

                # Broadcast to attendance room (Faculty + SmartBoard)
                await manager.broadcast_to_attendance(
                    session_id,
                    {
                        "event": "session_activated",
                        "session_id": session_id,
                        "status": SessionStatus.ACTIVE,
                        "timestamp": __import__("datetime").datetime.now(UTC).isoformat(),
                    },
                )

                # Broadcast to faculty private room as safety net
                await manager.broadcast_to_faculty(
                    faculty_id,
                    {
                        "event": "session_activated",
                        "session_id": session_id,
                        "status": SessionStatus.ACTIVE,
                        "timestamp": __import__("datetime").datetime.now(UTC).isoformat(),
                    },
                )

                section_payload = build_section_event("attendance_open", expires_in=120)
                await manager.broadcast_to_section(section_id, section_payload)
                logger.info(
                    ">>> P0: attendance_open emitted for session=%s section=%s",
                    session_id,
                    section_id,
                )

                # Broadcast to board private room so the SmartBoard receives
                # session_activated even if not yet subscribed to attendance:<sid>
                await manager.broadcast_to_board(
                    board_id,
                    {
                        "event": "session_activated",
                        "session_id": session_id,
                        "status": SessionStatus.ACTIVE,
                        "timestamp": __import__("datetime").datetime.now(UTC).isoformat(),
                    },
                )
            except Exception as e:
                logger.warning("Background post-activation failed for %s: %s", session_id, e)

        asyncio_create_task = __import__("asyncio").create_task
        asyncio_create_task(_background_post_activation())

        logger.info(
            "Session activation finalized: %s faculty=%s board=%s",
            session_id,
            faculty_id,
            board_id,
        )

        # Generate access_token for WebSocket auth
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

        return {
            "status": "success",
            "data": {
                "session_id": session_id,
                "access_token": access_token,
                "websocket_url": ws_url,
                "websocket_protocol": "v3.1",
                "server_timestamp_ms": int(time.time() * 1000),
                "course_name": course_name,
                "faculty_name": faculty_name,
                "roster_count": roster_count,
                "context_ids": {
                    "faculty_id": faculty_id,
                    "subject_id": subject_id,
                    "section_id": section_id,
                    "classroom_id": classroom_id,
                },
            },
        }


async def _resolve_session_metadata(
    faculty_id: str,
    subject_id: str,
    section_id: str,
) -> tuple[str, str, int]:
    """Best-effort fetch of human-readable metadata for the SmartBoard UI.

    Returns (course_name, faculty_name, roster_count). Missing docs degrade
    gracefully to display-only fallbacks; this never blocks activation.

    All three PostgreSQL reads run in parallel via asyncio.gather instead of
    sequentially, cutting metadata resolution from ~600ms to ~200ms.
    """
    import asyncio

    from sqlalchemy import func, select

    from app.core.database import get_session_factory

    course_name = subject_id
    faculty_name = faculty_id.split("@")[0] if "@" in faculty_id else faculty_id
    roster_count = 0

    async def _fetch_subject():
        nonlocal course_name
        try:
            from app.core.doc_cache import get_cached_doc

            subject_data = await get_cached_doc("subjects", subject_id)
            if subject_data:
                course_name = subject_data.get("subject_name") or course_name
        except Exception as e:
            logger.warning("subject lookup failed for %s: %s", subject_id, e)

    async def _fetch_faculty():
        nonlocal faculty_name
        try:
            from app.core.doc_cache import get_cached_doc

            faculty_data = await get_cached_doc("faculties", faculty_id)
            if faculty_data:
                faculty_name = faculty_data.get("name") or faculty_name
        except Exception as e:
            logger.warning("faculty lookup failed for %s: %s", faculty_id, e)

    async def _fetch_roster_count():
        nonlocal roster_count
        try:
            factory = get_session_factory()
            async with factory() as session:
                Enrollment = __import__("app.models.enrollment", fromlist=["Enrollment"]).Enrollment
                stmt = (
                    select(func.count())
                    .select_from(Enrollment)
                    .where(
                        Enrollment.section_id == section_id,
                        Enrollment.course_code == subject_id,
                        Enrollment.status == "active",
                    )
                )
                result = await session.execute(stmt)
                roster_count = result.scalar() or 0
        except Exception as e:
            logger.warning("roster count failed for section=%s: %s", section_id, e)

    await asyncio.gather(_fetch_subject(), _fetch_faculty(), _fetch_roster_count())

    return course_name, faculty_name, roster_count


async def _mark_faculty_present(
    session_id: str,
    faculty_id: str,
    classroom_id: str,
) -> None:
    """Record faculty attendance in Redis.

    This is the audit trail — proof that the faculty member was physically
    present to type the OTP on the Sentinel.
    """
    try:
        from app.core.redis import redis_client as _r

        if _r:
            await _r.hset(  # type: ignore
                f"session:{session_id}",
                "faculty_present_at",
                __import__("datetime").datetime.now(UTC).isoformat(),
            )
    except Exception as e:
        logger.warning("Failed to mark faculty present: %s", e)


async def _track_otp_failure(
    session_id: str,
    board_id: str,
    auth_payload: dict,
) -> int:
    """Track an OTP verification failure.

    Increments Redis OTP attempt counter, writes attempt metadata to PostgreSQL,
    and broadcasts an otp_failed WebSocket event to the session room so the
    faculty app can show real-time feedback.

    Returns the current attempt count (1-indexed).
    """
    from app.core.redis import redis_client as redis_c

    attempt_key = f"{OTP_ATTEMPT_PREFIX}{session_id}"
    attempt_count = 0

    if redis_c:
        try:
            attempt_count = await redis_c.incr(attempt_key)
            if attempt_count == 1:
                await redis_c.expire(attempt_key, SESSION_AUTH_TTL_SECONDS)
        except Exception as e:
            logger.warning("Failed to increment OTP attempt counter: %s", e)

    try:
        await _pg_update_session(
            session_id,
            {
                "otp_attempt_count": attempt_count,
                "otp_last_attempt_at": datetime.now(UTC).isoformat(),
                "otp_last_attempt_board": board_id,
            },
        )
    except Exception as e:
        logger.warning("Failed to write OTP attempt to PostgreSQL: %s", e)

    # Broadcast otp_failed WebSocket event to attendance room
    try:
        from app.services.system.websocket_manager import manager

        await manager.broadcast_to_attendance(
            session_id,
            {
                "event": "otp_failed",
                "session_id": session_id,
                "attempt_count": attempt_count,
                "retries_remaining": max(0, OTP_MAX_ATTEMPTS - attempt_count),
                "max_attempts": OTP_MAX_ATTEMPTS,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
        logger.info("WebSocket otp_failed broadcast for %s (attempt %d)", session_id, attempt_count)
    except Exception as ws_err:
        logger.warning("WebSocket otp_failed broadcast failed: %s", ws_err)

    return attempt_count


async def _mark_otp_verified(
    session_id: str,
    auth_payload: dict,
) -> None:
    """Mark OTP as verified in PostgreSQL and notify the faculty app.

    Writes otp_verified/otp_verified_at to the session document and broadcasts
    an otp_verified WebSocket event so the faculty attendance code screen can
    show "Board Connected ✓".
    """

    try:
        await _pg_update_session(
            session_id,
            {
                "otp_verified": True,
                "otp_verified_at": datetime.now(UTC).isoformat(),
                "board_connected": True,
            },
        )
        logger.info("OTP verified and written to PostgreSQL: session=%s", session_id)
    except Exception as e:
        logger.warning("Failed to write OTP verified to PostgreSQL: %s", e)

    # Broadcast otp_verified WebSocket event to attendance room (faculty listens)
    try:
        from app.services.system.websocket_manager import manager

        await manager.broadcast_to_attendance(
            session_id,
            {
                "event": "otp_verified",
                "session_id": session_id,
                "status": SessionStatus.ACTIVE,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
        logger.info("WebSocket otp_verified broadcast for %s", session_id)
    except Exception as ws_err:
        logger.warning("WebSocket otp_verified broadcast failed: %s", ws_err)

    # Broadcast board_online event so all clients in session room see board status
    try:
        from app.services.system.websocket_manager import manager

        await manager.broadcast_to_attendance(
            session_id,
            {
                "event": "board_online",
                "session_id": session_id,
                "status": SessionStatus.ACTIVE,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
        logger.info("WebSocket board_online broadcast for %s", session_id)
    except Exception as ws_err:
        logger.warning("WebSocket board_online broadcast failed: %s", ws_err)


async def _hydrate_critical_redis(
    session_id: str,
    hardware_id: str,
) -> None:
    """Synchronously hydrate minimal Redis keys needed for session lookup.

    Sets hardware_id in the session:{id} HSET. No PostgreSQL reads.
    Must be called before returning the OTP to eliminate the race between
    OTP delivery and Redis hydration.
    """
    if not redis_core.redis_client:
        return

    try:
        key = f"session:{session_id}"
        await redis_core.redis_client.hset(  # type: ignore
            key,
            mapping={"hardware_id": hardware_id},
        )
        await redis_core.redis_client.expire(key, 7200)

        logger.info(
            "Critical Redis hydrated: session=%s hw_id=%s...",
            session_id,
            hardware_id[:8],
        )
    except Exception as e:
        logger.error("Critical Redis hydration failed for %s: %s", session_id, e)


async def _hydrate_thundering_bird(
    session_id: str,
    hardware_id: str,
    classroom_id: str,
    section_id: str,
    expected_count: int,
    geofence: dict | None = None,
) -> None:
    """Hydrate Redis with essential session runtime fields only.

    With local hydration, the board already has the roster. Redis only needs:
    - hardware_id: board identity for this session
    - activated_at: timestamp for session age tracking

    Roster, geofence, expected_count, and device fingerprints are NOT stored
    in Redis — the board uses its local hydration data.
    """
    if not redis_core.redis_client:
        logger.warning("Thundering Bird unavailable — skipping hydration for %s", session_id)
        return

    try:
        key = f"session:{session_id}"
        await redis_core.redis_client.hset(  # type: ignore
            key,
            mapping={
                "hardware_id": hardware_id,
            },
        )
        await redis_core.redis_client.expire(key, 7200)

        logger.info(
            "Thundering Bird hydrated (minimal): session=%s hw_id=%s",
            session_id,
            hardware_id[:8],
        )
    except Exception as e:
        logger.warning("Thundering Bird hydration failed for %s: %s", session_id, e)


async def _pg_upsert_session(session_id: str, data: dict) -> None:
    """Upsert session record in PostgreSQL."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession

    try:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                pg_insert(AttendanceSession)
                .values(
                    id=session_id,
                    course_code=data.get("subject_id", ""),
                    section_id=data.get("section_id", ""),
                    faculty_id=data.get("faculty_id", ""),
                    room_id=data.get("room_id", ""),
                    slot_id=data.get("slot_id"),
                    academic_year=data.get("academic_year"),
                    semester=data.get("semester"),
                    status=data.get("status", "igniting"),
                )
                .on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "status": data.get("status", "igniting"),
                        "started_at": datetime.now(UTC).replace(tzinfo=None),
                        "room_id": data.get("room_id"),
                        "slot_id": data.get("slot_id"),
                        "academic_year": data.get("academic_year"),
                        "semester": data.get("semester"),
                    },
                )
            )
            await session.execute(stmt)
            await session.commit()
    except Exception as e:
        logger.warning("PG upsert failed for session=%s: %s", session_id, e)


async def _pg_update_session(session_id: str, updates: dict) -> None:
    """Update session fields in PostgreSQL."""
    from sqlalchemy import update as sa_update

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession

    mapped_columns = {c.name for c in AttendanceSession.__table__.columns}
    filtered = {k: v for k, v in updates.items() if k in mapped_columns}
    if not filtered:
        return
    if len(filtered) < len(updates):
        logger.debug(
            "PG update filtered out unmapped columns for session=%s: %s",
            session_id,
            set(updates) - mapped_columns,
        )

    try:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                sa_update(AttendanceSession)
                .where(AttendanceSession.id == session_id)
                .values(**filtered)
            )
            await session.execute(stmt)
            await session.commit()
    except Exception as e:
        logger.warning("PG update failed for session=%s: %s", session_id, e)
