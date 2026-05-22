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
  ActiveSessions in Firestore.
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
from app.core.constants import SessionStatus
from app.core.geofence import fetch_room_geofence
from app.core.session_id import generate_deterministic_session_id

logger = logging.getLogger(__name__)

SESSION_AUTH_PREFIX = "session_auth:"
OTP_INDEX_PREFIX = "session_auth:otp:"
SESSION_AUTH_TTL_SECONDS = 120

# Split-knowledge layout: the backend retains half1, the SmartBoard derives
# half2 = HMAC-SHA256(board_hardware_id, half1) and concatenates. The final
# secret used for QR HMAC is half1 + half2 — neither party alone holds it.
SECRET_HALF1_BYTES = 16        # 22 url-safe chars after base64
SECRET_HALF2_HEX_CHARS = 16    # leading hex chars of the HMAC digest


def _generate_otp() -> str:
    """6-digit numeric OTP suitable for human entry."""
    return "".join(secrets.choice("0123456789") for _ in range(6))


def _generate_secret_half1() -> str:
    """Random half1 — the only piece of the session secret the backend stores."""
    return secrets.token_urlsafe(SECRET_HALF1_BYTES)


def _derive_full_secret(half1: str, hardware_id: str) -> str:
    """Reconstruct the full session secret from half1 + board hardware id.

    Must mirror SmartBoard `idle_screen._deriveSecret`: half2 is the first
    16 hex chars of HMAC-SHA256(hardware_id, half1). The full secret = half1+half2
    is what every QR HMAC is keyed on, by both parties.
    """
    digest = hmac.new(hardware_id.encode("utf-8"), half1.encode("utf-8"), hashlib.sha256).hexdigest()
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
        # the Firestore doc + Redis caches (roster, devices) exist. We still
        # generate half1 here at ignition time — it is NEVER pre-generated.
        precreated_key = f"precreated:{session_id}"
        precreated_raw = await redis_core.redis_client.get(precreated_key) if redis_core.redis_client else None
        is_precreated = precreated_raw is not None

        # half1 is ALWAYS generated at ignition time — never pre-created
        session_secret_half1 = _generate_secret_half1()

        # Extract geofence from precreated data if available
        precreated_geofence = None
        if is_precreated:
            precreated_data = json.loads(precreated_raw)
            precreated_geofence = precreated_data.get("geofence")
            logger.info(
                "Pre-created session detected: %s (half1 generated at ignition)", session_id,
            )

        auth_payload = {
            "otp": otp,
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
                session_id, smartboard_id, faculty_id, SESSION_AUTH_TTL_SECONDS, is_precreated,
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

        # ── Firestore IGNITING — triggers student Firebase listener ──
        try:
            from app.core.firebase import SERVER_TIMESTAMP, db

            if is_precreated:
                # Doc already exists with full metadata — just toggle status
                await db.collection("sessions").document(session_id).update({
                    "status": SessionStatus.IGNITING,
                    "ignited_at": SERVER_TIMESTAMP,
                })
                logger.info("Firestore IGNITING toggled (precreated) for session %s", session_id)
            else:
                # Normal flow: create doc with geofence
                geofence = await fetch_room_geofence(classroom_id)
                await db.collection("sessions").document(session_id).set(
                    {
                        "status": SessionStatus.IGNITING,
                        "geofence": {
                            "lat": geofence["lat"],
                            "lng": geofence["lng"],
                            "radius_meters": geofence["radius"],
                        },
                        "ignited_at": SERVER_TIMESTAMP,
                    },
                    merge=True,
                )
                logger.info("Firestore IGNITING set for session %s", session_id)
        except Exception as e:
            logger.warning("Failed to set IGNITING state in Firestore: %s", e)

        # Dispatch OTP to faculty device (async — do not block the response)
        asyncio_create_task = __import__("asyncio").create_task
        asyncio_create_task(_dispatch_otp(faculty_id, otp))

        # The OTP is included for trusted same-process callers (e.g. the
        # /faculty/start_session bridge) that need to surface it back to the
        # faculty's own device. The public `/session/ignite` handler constructs
        # IgnitionResponse from named fields and never echoes `otp` on the wire.
        return {
            "status": "otp_sent",
            "session_id": session_id,
            "otp": otp,
            "expires_at": expires_at,
            "message": "OTP sent to faculty device. Check your email and enter it on the SmartBoard to activate.",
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

        session_id = session_id_raw.decode() if isinstance(session_id_raw, bytes) else session_id_raw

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

        # Defense in depth: re-verify the OTP from the payload. The index
        # match alone is not authoritative — a stale index key from a prior
        # session reuse could in theory survive past payload eviction.
        stored_otp = auth_payload.get("otp")
        if not stored_otp or stored_otp != otp:
            pipe = redis_core.redis_client.pipeline()
            pipe.delete(_auth_key(session_id))
            pipe.delete(_otp_index_key(otp))
            await pipe.execute()
            logger.warning("OTP mismatch on activation: session=%s board=%s", session_id, board_id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "OTP_MISMATCH",
                    "message": "Invalid OTP. Ask the faculty to start a new session.",
                },
            )

        expected_board = auth_payload.get("smartboard_id")
        if expected_board and expected_board != board_id:
            logger.warning(
                "Board mismatch: session=%s expected=%s got=%s",
                session_id, expected_board, board_id,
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

        half1 = auth_payload["session_secret_half1"]
        hw_id = hardware_id or board_id
        faculty_id = auth_payload["faculty_id"]
        classroom_id = auth_payload["classroom_id"]
        section_id = auth_payload["section_id"]
        subject_id = auth_payload["subject_id"]

        # Enrichment for the SmartBoard UI. These reads are best-effort —
        # if Firestore is slow we still return the activation success.
        course_name, faculty_name, roster_count = await _resolve_session_metadata(
            faculty_id=faculty_id, subject_id=subject_id, section_id=section_id,
        )

        # Background tasks: for pre-created sessions, use lightweight path
        # (status toggle + hydrate session:{id} HSET with ignition-generated half1).
        # For ad-hoc sessions, full post-activation work (doc creation + hydration).
        asyncio_create_task = __import__("asyncio").create_task
        is_precreated = auth_payload.get("_precreated", False)

        if is_precreated:
            precreated_geofence = auth_payload.get("_precreated_geofence")
            asyncio_create_task(
                _lightweight_activation(
                    session_id=session_id,
                    faculty_id=faculty_id,
                    classroom_id=classroom_id,
                    board_id=board_id,
                    hw_id=hw_id,
                    half1=half1,
                    section_id=section_id,
                    roster_count=roster_count,
                    geofence=precreated_geofence,
                )
            )
        else:
            asyncio_create_task(
                _post_activation_work(
                    session_id=session_id,
                    session_secret_half1=half1,
                    faculty_id=faculty_id,
                    classroom_id=classroom_id,
                    section_id=section_id,
                    subject_id=subject_id,
                    device_id=hw_id,
                    board_id=board_id,
                    roster_count=roster_count,
                    faculty_name=faculty_name,
                    course_name=course_name,
                )
            )

        logger.info(
            "Session activated: %s faculty=%s board=%s (precreated=%s)",
            session_id, faculty_id, board_id, is_precreated,
        )

        return {
            "status": "success",
            "data": {
                "session_id": session_id,
                "session_secret_half1": half1,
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


async def _dispatch_otp(faculty_id: str, otp: str) -> None:
    """Dispatch OTP to the faculty device.

    Currently logs the OTP and delegates to the existing email dispatch.
    In development mode, the OTP is already returned in the Phase 1 response
    so the faculty can see it directly on their phone.
    """
    try:
        from app.utils.email_utils import send_otp_email
        await send_otp_email(faculty_id, otp, "IntelliAttend - Session Ignition PIN")
    except Exception as e:
        logger.warning("OTP email dispatch failed for %s: %s", faculty_id, e)


async def _resolve_session_metadata(
    faculty_id: str,
    subject_id: str,
    section_id: str,
) -> tuple[str, str, int]:
    """Best-effort fetch of human-readable metadata for the SmartBoard UI.

    Returns (course_name, faculty_name, roster_count). Missing docs degrade
    gracefully to display-only fallbacks; this never blocks activation.

    All three Firestore reads run in parallel via asyncio.gather instead of
    sequentially, cutting metadata resolution from ~600ms to ~200ms.
    """
    import asyncio

    from app.core.firebase import db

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
            count_result = await db.collection("students").where("section_id", "==", section_id).count().get()
            if count_result:
                roster_count = int(count_result[0][0].value)
        except Exception as e:
            logger.warning("roster count failed for section=%s: %s", section_id, e)

    await asyncio.gather(_fetch_subject(), _fetch_faculty(), _fetch_roster_count())

    return course_name, faculty_name, roster_count


async def _lightweight_activation(
    session_id: str,
    faculty_id: str,
    classroom_id: str,
    board_id: str,
    hw_id: str,
    half1: str,
    section_id: str,
    roster_count: int,
    geofence: dict | None = None,
) -> None:
    """Background work for pre-created sessions.

    The Firestore doc + Redis caches (roster, devices) were created by
    WarmingService, but the session:{id} HSET (which requires half1)
    was deliberately skipped. We create it now:
      1. Mark faculty presence (audit trail)
      2. Toggle status from SCHEDULED → ACTIVE
      3. Hydrate session:{id} HSET with half1 + geofence + roster metadata
    """
    await _mark_faculty_present(session_id, faculty_id, classroom_id)

    try:
        from app.core.firebase import SERVER_TIMESTAMP, db

        await db.collection("sessions").document(session_id).update({
            "status": "active",
            "smart_board_id": board_id,
            "activated_at": SERVER_TIMESTAMP,
        })
        from app.core.redis import redis_client as board_redis
        if board_redis:
            try:
                await board_redis.set(
                    f"board:session:{board_id}",
                    json.dumps({"session_id": session_id, "status": "active"}),
                    ex=7200,
                )
            except Exception:
                pass
        logger.info(
            "Lightweight activation: session %s toggled ACTIVE (faculty=%s, board=%s)",
            session_id, faculty_id, board_id,
        )
    except Exception as e:
        logger.warning("Lightweight activation: Firestore update failed for %s: %s", session_id, e)

    # Hydrate session:{id} HSET with the ignition-generated half1
    # (WarmingService skipped this to avoid pre-generating the secret)
    await _hydrate_thundering_bird(
        session_id=session_id,
        session_secret_half1=half1,
        hardware_id=hw_id,
        classroom_id=classroom_id,
        section_id=section_id,
        expected_count=roster_count,
        geofence=geofence,
    )


async def _post_activation_work(
    session_id: str,
    session_secret_half1: str,
    faculty_id: str,
    classroom_id: str,
    section_id: str,
    subject_id: str,
    device_id: str,
    board_id: str,
    roster_count: int,
    faculty_name: str,
    course_name: str,
) -> None:
    """Background tasks that run after successful OTP verification.

    Fire-and-forget — the Sentinel already has its half1. If any task fails
    it logs but does not revert the activation.

    Fetches the classroom geofence ONCE and flattens it into BOTH the
    Firestore ActiveSession document (for the mobile "Bouncer") and the
    Redis HSET (for the server-side Trust Engine hot path).

    All three post-activation tasks run in parallel via asyncio.gather
    instead of sequentially, preventing faculty-presence writes from
    blocking the ActiveSessions write and Redis hydration.
    """
    import asyncio

    from app.core.redis import redis_client

    geofence = await fetch_room_geofence(classroom_id)

    tasks = [
        _mark_faculty_present(session_id, faculty_id, classroom_id),
        _activate_firestore_session(
            session_id=session_id,
            session_secret_half1=session_secret_half1,
            faculty_id=faculty_id,
            faculty_name=faculty_name,
            classroom_id=classroom_id,
            section_id=section_id,
            subject_id=subject_id,
            subject_name=course_name,
            device_id=device_id,
            roster_count=roster_count,
            geofence_lat=geofence["lat"],
            geofence_lng=geofence["lng"],
            geofence_radius=geofence["radius"],
        ),
        _hydrate_thundering_bird(
            session_id, session_secret_half1, device_id, classroom_id, section_id, roster_count,
            geofence=geofence,
        ),
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, Exception):
            logger.error("Post-activation task failed for %s: %s", session_id, result)

    if redis_client:
        try:
            await redis_client.set(
                f"board:session:{board_id}",
                session_id,
                ex=7200,
            )
        except Exception as e:
            logger.warning("Failed to set board:session mapping for %s: %s", board_id, e)


async def _mark_faculty_present(
    session_id: str,
    faculty_id: str,
    classroom_id: str,
) -> None:
    """Record faculty attendance in Firestore.

    This is the audit trail — proof that the faculty member was physically
    present to type the OTP on the Sentinel.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db

    attendance_id = f"{faculty_id}_{session_id}"
    await db.collection("faculty_attendance").document(attendance_id).set(
        {
            "faculty_id": faculty_id,
            "session_id": session_id,
            "classroom_id": classroom_id,
            "status": "present",
            "verified_by": "otp_ignition",
            "timestamp": SERVER_TIMESTAMP,
        },
        merge=True,
    )
    logger.info("Faculty presence recorded: %s in session %s", faculty_id, session_id)


async def _activate_firestore_session(
    session_id: str,
    session_secret_half1: str,
    faculty_id: str,
    faculty_name: str,
    classroom_id: str,
    section_id: str,
    subject_id: str,
    subject_name: str,
    device_id: str,
    roster_count: int,
    geofence_lat: float | None = None,
    geofence_lng: float | None = None,
    geofence_radius: int = 40,
) -> None:
    """Write the ActiveSessions read-model that the SmartBoard, Student, and
    Faculty apps all subscribe to.

    Includes the ``geofence`` sub-object (``lat``, ``lng``, ``radius_meters``)
    so the student mobile app can run client-side distance checks (the "Bouncer")
    the moment the Firestore snapshot fires, without a secondary query.

    Only half1 lives in Firestore — never the full secret. Half1 is enough for
    the SmartBoard to re-derive the full secret on its own; nobody else needs it.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db

    doc = {
        "session_id": session_id,
        "status": "active",
        "faculty_id": faculty_id,
        "faculty_name": faculty_name,
        "classroom_id": classroom_id,
        "section_id": section_id,
        "class_id": section_id,  # LEGACY BRIDGE: remove when Mobile v2 ships
        "subject_id": subject_id,
        "subject_name": subject_name,
        "smart_board_id": device_id,
        "session_secret_half1": session_secret_half1,
        "present_count": 0,
        "expected_count": roster_count,
        "rotation_sequence": 0,
        "ignited_at": SERVER_TIMESTAMP,
    }

    if geofence_lat is not None and geofence_lng is not None:
        doc["geofence"] = {
            "lat": geofence_lat,
            "lng": geofence_lng,
            "radius_meters": geofence_radius,
        }

    await db.collection("sessions").document(session_id).set(doc, merge=True)
    logger.info("Firestore ActiveSession updated: %s (geofence=%s)", session_id, "set" if "geofence" in doc else "unavailable")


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

    Non-hot-path metadata (faculty name, subject, etc.) stays in Firestore
    — never loaded during student scan.

    When ``geofence`` is provided (pre-fetched by ``_post_activation_work``)
    it is used directly, avoiding a redundant Firestore read.  Otherwise the
    collection is queried here as a fallback.
    """
    if not redis_core.redis_client:
        logger.warning("Thundering Bird unavailable — skipping hydration for %s", session_id)
        return

    try:
        # ── Geofence resolution ───────────────────────────────────
        # Accept pre-fetched data (caller in _post_activation_work
        # already paid the Firestore read).  Fall back to fetching
        # classrooms here for any other caller.
        lat: float | None = geofence.get("lat") if geofence else None
        lng: float | None = geofence.get("lng") if geofence else None
        radius: int = (geofence or {}).get("radius", 40)

        if lat is None or lng is None:
            from app.core.firebase import db

            try:
                classroom_doc = await db.collection("classrooms").document(classroom_id).get()
                if classroom_doc.exists:
                    cd = classroom_doc.to_dict()
                    lat = cd.get("latitude") or (cd.get("coordinates") or {}).get("latitude")
                    lng = cd.get("longitude") or (cd.get("coordinates") or {}).get("longitude")
                    if lat is not None and lng is not None:
                        radius = cd.get("gps_override_radius", 40)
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
            from app.core.firebase import db
            async for doc in db.collection("students").where("section_id", "==", section_id).stream():
                roster.add(doc.id)
            
            if roster:
                try:
                    await redis_core.redis_client.sadd(section_cache_key, *roster)
                    await redis_core.redis_client.expire(section_cache_key, 86400)  # 24h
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
            from app.core.firebase import db
            async for doc in db.collection("users").where("section_id", "==", section_id).stream():
                data = doc.to_dict()
                device_id = data.get("device_id") or data.get("deviceId")
                if device_id:
                    device_map[doc.id] = device_id
            
            if device_map:
                try:
                    await redis_core.redis_client.hset(device_cache_key, mapping=device_map)
                    await redis_core.redis_client.expire(device_cache_key, 86400)  # 24h
                except Exception as e:
                    logger.warning("Failed to cache devices in Redis: %s", e)

        if device_map:
            pipeline.hset(f"devices:{session_id}", mapping=device_map)
            pipeline.expire(f"devices:{session_id}", 7200)

        await pipeline.execute()
        logger.info(
            "Thundering Bird hydrated: session=%s roster=%d devices=%d",
            session_id, len(roster), len(device_map),
        )
    except Exception as e:
        logger.warning("State hydration failed for %s: %s", session_id, e)
