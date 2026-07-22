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
import hmac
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

# Split-knowledge layout: the backend retains half1, the SmartBoard derives
# half2 = HMAC-SHA256(board_hardware_id, half1) and concatenates. The final
# secret used for QR HMAC is half1 + half2 — neither party alone holds it.
SECRET_HALF1_BYTES = 16  # 22 url-safe chars after base64
SECRET_HALF2_HEX_CHARS = 16  # leading hex chars of the HMAC digest


def _generate_otp() -> str:
    """4-digit numeric OTP suitable for human entry."""
    return "".join(secrets.choice("0123456789") for _ in range(4))


def _generate_secret_half1() -> str:
    """Random half1 — the only piece of the session secret the backend stores."""
    return secrets.token_urlsafe(SECRET_HALF1_BYTES)


def _derive_full_secret(half1: str, hardware_id: str) -> str:
    """Reconstruct the full session secret from half1 + board hardware id.

    Must mirror SmartBoard `idle_screen._deriveSecret`: half2 is the first
    16 hex chars of HMAC-SHA256(hardware_id, half1). The full secret = half1+half2
    is what every QR HMAC is keyed on, by both parties.
    """
    digest = hmac.new(
        hardware_id.encode("utf-8"), half1.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return half1 + digest[:SECRET_HALF2_HEX_CHARS]


def _auth_key(session_id: str) -> str:
    return f"{SESSION_AUTH_PREFIX}{session_id}"


def _otp_index_key(otp: str) -> str:
    return f"{OTP_INDEX_PREFIX}{otp}"


class IgnitionService:
    """
    Orchestrates the Two-Phase Cryptographic Ignition.
    """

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

        # half1 is ALWAYS generated at ignition time — never pre-created
        session_secret_half1 = _generate_secret_half1()

        # Extract geofence from precreated data if available
        precreated_geofence = None
        if is_precreated:
            precreated_data = json.loads(precreated_raw)
            precreated_geofence = precreated_data.get("geofence")
            logger.info(
                "Pre-created session detected: %s (half1 generated at ignition)",
                session_id,
            )

        otp_hash = hashlib.sha256(otp.encode()).hexdigest()
        auth_payload = {
            "otp_hash": otp_hash,
            "session_secret_half1": session_secret_half1,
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

        # ── Critical Redis hydration (synchronous, no PostgreSQL reads) ──
        # Must complete before returning the OTP to eliminate the race:
        # if faculty types OTP before _instant_activation() finishes,
        # student scans would fail with "Session not found in Redis cache".
        # This sets only the essential fields (half1, hardware_id, sid_hash).
        await _hydrate_critical_redis(
            session_id=session_id,
            session_secret_half1=session_secret_half1,
            hardware_id=smartboard_id,
        )

        # ── Synchronous PostgreSQL write ──────────────────────────────
        # The _instant_activation background task also calls _pg_upsert_session,
        # but board.py's SessionService.transition() queries PostgreSQL after
        # OTP verification completes. If the background task hasn't finished
        # by then, transition() returns 404 "Session not found".
        # Writing here ensures the record exists before the OTP is returned.
        await _pg_upsert_session(
            session_id,
            {
                "session_id": session_id,
                "subject_id": subject_id,
                "section_id": section_id,
                "faculty_id": faculty_id,
                "room_id": classroom_id,
                "status": SessionStatus.IGNITING,
            },
        )

        async def _instant_activation():
            try:
                # Resolve human-readable metadata in parallel (Phase 1 enrichment)
                course_name, faculty_name, roster_count = await _resolve_session_metadata(
                    faculty_id=faculty_id,
                    subject_id=subject_id,
                    section_id=section_id,
                )

                geofence = precreated_geofence
                if not geofence:
                    geofence = await fetch_room_geofence(classroom_id)

                # 1. Enrich Thundering Bird (Redis) with roster, devices, geofence
                # Critical fields (half1, hardware_id, sid_hash) were already set
                # synchronously in request_ignition() before returning the OTP.
                await _hydrate_thundering_bird(
                    session_id=session_id,
                    session_secret_half1=session_secret_half1,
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
                except Exception:
                    pass

                # --- Persist PREPARING in Redis for recoverability ---
                # This must exist before the IGNITING write so that any late-joining
                # client calling GET /session/current-state during the transition
                # window sees PREPARING instead of IDLE.
                from app.core.redis import redis_client as _r

                try:
                    await _r.set(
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
                    "session_secret_half1": session_secret_half1,
                    "hardware_id": smartboard_id,
                    "present_count": 0,
                    "expected_count": roster_count,
                    "ignited_at": datetime.now(UTC).isoformat(),
                    "board_connected": False,
                    "otp_verified": False,
                    "otp_attempt_count": 0,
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
                    await _r.set(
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

            except Exception as e:
                logger.error("Failed to perform instant activation for %s: %s", session_id, e)

        # Dispatch instant activation and OTP in background — response is immediate.
        asyncio_create_task = __import__("asyncio").create_task
        asyncio_create_task(_instant_activation())

        # The OTP is included for trusted same-process callers (e.g. the
        # /faculty/start_session bridge) that need to surface it back to the
        # faculty's own device. The public `/session/ignite` handler constructs
        # IgnitionResponse from named fields and never echoes `otp` on the wire.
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

        half1 = auth_payload["session_secret_half1"]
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
                current_status_raw = await _r.hget(f"session:{session_id}", "status")
                if current_status_raw:
                    current_status = (
                        current_status_raw.decode()
                        if isinstance(current_status_raw, bytes)
                        else current_status_raw
                    )
                    if current_status != SessionStatus.ACTIVE:
                        SessionStatus.assert_can_transition(current_status, SessionStatus.ACTIVE)

                await _r.hset(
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
                await _r.hset(f"session:{session_id}", "status", SessionStatus.ACTIVE)
        except Exception as e:
            logger.warning("Failed to set status=active in Redis: %s", e)

        # ── BACKGROUND: Non-critical tasks (faculty presence, Redis enrichment, WebSocket) ──
        async def _background_post_activation():
            try:
                await _mark_faculty_present(session_id, faculty_id, classroom_id)

                from app.core.redis import redis_client as _r

                if _r:
                    await _r.hset(f"session:{session_id}", "hardware_id", hw_id)
                    await _r.set(
                        f"board:session:{board_id}",
                        json.dumps({"session_id": session_id, "status": SessionStatus.ACTIVE}),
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
                "session_secret_half1": half1,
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
            from app.core.redis import redis_client

            if redis_client:
                cached = await redis_client.scard(f"roster_cache:{section_id}")
                if cached:
                    roster_count = int(cached)
                    return
            factory = get_session_factory()
            async with factory() as session:
                stmt = (
                    select(func.count())
                    .select_from(
                        __import__("app.models.enrollment", fromlist=["Enrollment"]).Enrollment
                    )
                    .where(
                        __import__(
                            "app.models.enrollment", fromlist=["Enrollment"]
                        ).Enrollment.section_id
                        == section_id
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
            await _r.hset(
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
    session_secret_half1: str,
    hardware_id: str,
) -> None:
    """Synchronously hydrate minimal Redis keys needed for scan validation.

    Sets only session_secret_half1 and hardware_id in the session:{id} HSET,
    plus the sid_hash reverse index for v7.0 QR resolution. No PostgreSQL
    reads — uses only data already available at request_ignition time.

    Must be called before returning the OTP to eliminate the race between
    OTP delivery and Redis hydration. Full enrichment (roster, devices,
    geofence, expected_count) follows asynchronously via _hydrate_thundering_bird().
    """
    if not redis_core.redis_client:
        return

    try:
        pipeline = redis_core.redis_client.pipeline()

        sid_hash = hashlib.sha256(session_id.encode("utf-8")).digest()[:6]
        sid_hash_hex = sid_hash.hex()
        pipeline.set(f"v7:sid_hash:{sid_hash_hex}", session_id, ex=7200)

        key = f"session:{session_id}"
        pipeline.hset(
            key,
            mapping={
                "session_secret_half1": session_secret_half1,
                "hardware_id": hardware_id,
            },
        )
        pipeline.expire(key, 7200)

        await pipeline.execute()
        logger.info(
            "Critical Redis hydrated: session=%s half1=%s... hw_id=%s...",
            session_id,
            session_secret_half1[:8],
            hardware_id[:8],
        )
    except Exception as e:
        logger.error("Critical Redis hydration failed for %s: %s", session_id, e)


async def _hydrate_thundering_bird(
    session_id: str,
    session_secret_half1: str,
    hardware_id: str,
    classroom_id: str,
    section_id: str,
    expected_count: int,
    geofence: dict | None = None,
) -> None:
    """Hydrate Redis with only what the student-scan hot path needs.

    Stores the TWO split-knowledge pieces (half1 + hardware_id) instead of
    the pre-computed full secret. The validation path reconstructs the full
    secret at call time via HMAC — the full secret never persists anywhere.

    HSET fields (~100 bytes per session):
      session_secret_half1 — server-generated random half (22 chars)
      hardware_id          — board hardware fingerprint (64 hex chars)
      lat                  — classroom latitude for GPS geofence
      lng                  — classroom longitude for GPS geofence
      radius               — geofence radius in meters
      expected_count       — total enrolled students for auto-completion check

    Non-hot-path metadata (faculty name, subject, etc.) stays in PostgreSQL
    — never loaded during student scan.

    When ``geofence`` is provided (pre-fetched by ``_post_activation_work``)
    it is used directly, avoiding a redundant PostgreSQL read.  Otherwise the
    collection is queried here as a fallback.
    """
    if not redis_core.redis_client:
        logger.warning("Thundering Bird unavailable — skipping hydration for %s", session_id)
        return

    try:
        # ── Geofence resolution ───────────────────────────────────
        # Accept pre-fetched data (caller in _post_activation_work
        # classrooms here for any other caller.
        lat: float | None = geofence.get("lat") if geofence else None
        lng: float | None = geofence.get("lng") if geofence else None
        radius: int = (geofence or {}).get("radius", 40)

        if lat is None or lng is None:
            try:
                from app.core.database import get_session_factory
                from sqlalchemy import select
                from app.models.department import Room

                factory = get_session_factory()
                async with factory() as session:
                    stmt = select(Room).where(Room.id == classroom_id)
                    result = await session.execute(stmt)
                    room = result.scalar_one_or_none()
                    if room:
                        lat = room.latitude
                        lng = room.longitude
                        if lat is not None and lng is not None:
                            radius = room.geofence_radius or 40
            except Exception:
                logger.warning("Failed to fetch classroom geofence for %s", classroom_id)

        pipeline = redis_core.redis_client.pipeline()

        # ── v7.0: Reverse index — sid_hash → session_id ─────────────
        # The v7.0 binary QR format embeds only SHA256(sessionId)[:6].
        # This reverse index lets the server resolve the full session_id
        # when a student submits a scan (without sending session_id in the request).
        sid_hash = hashlib.sha256(session_id.encode("utf-8")).digest()[:6]
        sid_hash_hex = sid_hash.hex()  # 12 hex chars
        pipeline.set(f"v7:sid_hash:{sid_hash_hex}", session_id, ex=7200)

        # ── Validation HSET: secret + geofence + count ─────────────
        fields = {
            "session_secret_half1": session_secret_half1,
            "hardware_id": hardware_id,
            "expected_count": str(expected_count),
        }
        if lat is not None and lng is not None:
            fields["lat"] = str(lat)
            fields["lng"] = str(lng)
            fields["radius"] = str(radius)

        key = f"session:{session_id}"
        pipeline.hset(key, mapping=fields)
        pipeline.expire(key, 7200)

        # ── Student roster (SET) for O(1) enrollment check ──────────
        roster = set()
        section_cache_key = f"roster_cache:{section_id}"

        try:
            cached_roster = await redis_core.redis_client.smembers(section_cache_key)
            if cached_roster:
                roster = set(cached_roster)
                logger.debug("Roster for section %s fetched from Redis cache", section_id)
        except Exception as e:
            logger.warning("Redis roster cache lookup failed: %s", e)

        if not roster:
            try:
                from app.core.database import get_session_factory
                from sqlalchemy import select
                from app.models.user import User
                from app.models.student_profile import StudentProfile

                factory = get_session_factory()
                async with factory() as session:
                    stmt = (
                        select(User.id)
                        .join(StudentProfile, User.id == StudentProfile.user_id)
                        .where(StudentProfile.section_id == section_id)
                    )
                    result = await session.execute(stmt)
                    roster = {row[0] for row in result.all()}
            except Exception as e:
                logger.warning("Failed to fetch roster from PG for section=%s: %s", section_id, e)

            if roster:
                try:
                    await redis_core.redis_client.sadd(section_cache_key, *roster)
                    await redis_core.redis_client.expire(section_cache_key, 86400)
                except Exception as e:
                    logger.warning("Failed to cache roster in Redis: %s", e)

        if roster:
            pipeline.sadd(f"roster:{session_id}", *roster)
            pipeline.expire(f"roster:{session_id}", 7200)
            # Overwrite expected_count with actual roster size
            pipeline.hset(key, "expected_count", str(len(roster)))

        # ── Device fingerprints (HASH) for O(1) hardware binding ────
        device_map = {}
        device_cache_key = f"devices_cache:{section_id}"

        try:
            cached_devices = await redis_core.redis_client.hgetall(device_cache_key)
            if cached_devices:
                device_map = cached_devices
                logger.debug("Devices for section %s fetched from Redis cache", section_id)
        except Exception as e:
            logger.warning("Redis device cache lookup failed: %s", e)

        if not device_map:
            try:
                from app.core.database import get_session_factory
                from sqlalchemy import select
                from app.models.user import User
                from app.models.department import Device

                factory = get_session_factory()
                async with factory() as session:
                    stmt = (
                        select(User.firebase_uid, Device.device_fingerprint)
                        .join(Device, User.id == Device.user_id)
                        .where(Device.status == "active")
                    )
                    result = await session.execute(stmt)
                    for fb_uid, fp in result.all():
                        if fb_uid and fp:
                            device_map[fb_uid] = fp
            except Exception as e:
                logger.warning("Failed to fetch devices from PG: %s", e)

            if device_map:
                try:
                    await redis_core.redis_client.hset(device_cache_key, mapping=device_map)
                    await redis_core.redis_client.expire(device_cache_key, 86400)
                except Exception as e:
                    logger.warning("Failed to cache devices in Redis: %s", e)

        if device_map:
            pipeline.hset(f"devices:{session_id}", mapping=device_map)
            pipeline.expire(f"devices:{session_id}", 7200)

        await pipeline.execute()
        logger.info(
            "Thundering Bird hydrated: session=%s roster=%d devices=%d",
            session_id,
            len(roster),
            len(device_map),
        )
    except Exception as e:
        logger.warning("State hydration failed for %s: %s", session_id, e)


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
                    status=data.get("status", "igniting"),
                )
                .on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "status": data.get("status", "igniting"),
                        "started_at": datetime.now(UTC).replace(tzinfo=None),
                        "room_id": data.get("room_id"),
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
