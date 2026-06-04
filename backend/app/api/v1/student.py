"""
Student API routes - Placeholders for Phase 4
Contract-aligned endpoints for Mobile ↔ Server communication.
"""

import base64
import hashlib
import hmac
import logging
import math
import secrets
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse

from app.core import redis as redis_core
from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile
from app.schemas.keystore_schema import (
    KeystoreEnrollRequest,
    KeystoreEnrollResponse,
    KeystoreStatusResponse,
)
from app.schemas.poison_pill_schema import PoisonPillRequest, PoisonPillResponse
from app.schemas.student_schema import (
    AttendanceVerifyContractRequest,
    AttendanceVerifyContractResponse,
    ChallengeResponse,
    DeviceRegistrationRequest,
    EnrollmentContractRequest,
    EnrollmentContractResponse,
    NonceResponse,
    RegistrationCompleteRequest,
    RegistrationInitiateRequest,
    RegistrationVerifyRequest,
    TimetableResponse,
)
from app.services.device_service import DeviceService
from app.services.idempotency_service import IdempotencyService
from app.services.keystore_service import KeystoreService
from app.services.poison_pill_service import PoisonPillService
from app.services.student_registration_service import StudentRegistrationService
from app.services.student_service import StudentService

logger = logging.getLogger(__name__)
router = APIRouter()

EARTH_RADIUS_METERS = 6_371_000

import asyncio
import json as json_lib


@router.post("/keystore/enroll", response_model=KeystoreEnrollResponse)
async def keystore_enroll(
    request: KeystoreEnrollRequest,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Enroll a hardware-backed public key for this student.

    Accepts DER-encoded ECDSA P-256 public key plus platform attestation blob.
    Android: X.509 certificate chain from KeyStore.setAttestationChallenge().
    iOS: App Attest assertion from DCAppAttestService.attestKey().

    Once enrolled, the key is locked to this student's roll number.
    Re-enrollment requires admin approval.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only students can enroll keys."
        )

    return await KeystoreService.enroll(
        roll_number=current_user.id,
        public_key_der_b64=request.public_key_der,
        attestation_blob_b64=request.attestation_blob,
        platform=request.platform,
        device_id=request.device_id,
        device_fingerprint=request.device_fingerprint,
        monotonic_anchor_ms=request.monotonic_anchor_ms,
    )


@router.get("/keystore/status", response_model=KeystoreStatusResponse)
async def keystore_status(
    current_user: UserProfile = Depends(get_current_user),
):
    """Check whether the current student has a hardware key enrolled."""
    return await KeystoreService.get_status(current_user.id)


@router.post("/device/compromised", response_model=PoisonPillResponse)
async def device_compromised(
    request: PoisonPillRequest,
):
    """
    Report a compromised device (Poison Pill).

    This endpoint deliberately does NOT require a valid JWT because the
    mobile app revokes its own token BEFORE queuing the pill. Authentication
    is via the ECDSA signature against the enrolled public key.

    The pill's canonical signed payload:
      "roll_number|device_id|reason|monotonic_timestamp_ms|nonce_or_pill_id"

    On valid pill:
      - Account LOCKED
      - Device flagged as compromised
      - All Firebase tokens revoked
      - Admin notified

    Rate-limited: 1 accepted pill per device per 24 hours.
    """
    return await PoisonPillService.process_pill(
        roll_number=request.roll_number,
        device_id=request.device_id,
        reason=request.reason,
        monotonic_timestamp_ms=request.monotonic_timestamp_ms,
        nonce_or_pill_id=request.nonce_or_pill_id,
        signature_hex=request.signature,
    )


@router.get("/active-session")
async def get_active_session_for_student(
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Returns the currently active session for this student's section.

    Cost Optimization (v6.0):
    - Uses section_id from JWT (cached at login) → 0 Firestore reads for identity
    - Single Firestore query on ActiveSessions (indexed) → 1 read
    - Total cost: 1 Firestore read per call

    Usage: Fallback for when Firestore snapshot listeners miss an update.
    The mobile app should primarily use a Firestore snapshot listener (0 cost after init).
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only students can check active sessions."
        )

    section_id = current_user.section_id
    if not section_id:
        return {"session": None, "message": "No section assigned to your profile."}

    from google.cloud.firestore import FieldFilter

    from app.core.firebase import db

    # Single indexed query — 1 Firestore read
    active_query = (
        db.collection("sessions")
        .where(filter=FieldFilter("section_id", "==", section_id))
        .where(filter=FieldFilter("status", "==", "active"))
        .limit(1)
    )

    docs = []
    async for doc in active_query.stream():
        docs.append({"session_id": doc.id, **doc.to_dict()})

    if not docs:
        return {"session": None, "message": "No active session for your section."}

    session = docs[0]
    # Strip sensitive fields before returning to client
    safe_session = {
        "session_id": session.get("session_id"),
        "subject_id": session.get("subject_id"),
        "section_id": session.get("section_id"),
        "room_id": session.get("room_id"),
        "faculty_id": session.get("faculty_id"),
        "faculty_email": session.get("faculty_email"),
        "status": session.get("status"),
        "ignition_time": str(session.get("ignition_time", "")),
        "geofence": session.get("geofence"),
    }

    return {"session": safe_session, "message": "Active session found."}


@router.get("/session/stream")
async def student_session_stream(student_id: str = Query(...)):
    """
    SSE (Server-Sent Events) endpoint for real-time session state updates.

    The student app connects to this endpoint to receive push notifications
    when a session transitions through its lifecycle:
      - session_activated (board verified OTP → status=active)
      - session_ended     (session terminated)

    The endpoint subscribes to the Redis `student:events` pub/sub channel
    and filters events for the requesting student's section.

    If Redis is unavailable, falls back to polling Firestore every 3 seconds.
    """
    from fastapi.responses import StreamingResponse

    # Lookup student's section_id
    section_id = None
    if redis_core.redis_client:
        section_id_raw = await redis_core.redis_client.get(f"student_section:{student_id}")
        if section_id_raw:
            section_id = section_id_raw.decode() if isinstance(section_id_raw, bytes) else section_id_raw

    if not section_id:
        try:
            student_doc = await db.collection("users").document(student_id).get()
            if student_doc.exists:
                section_id = student_doc.to_dict().get("section_id")
        except Exception as e:
            logger.warning("Failed to lookup section for student %s: %s", student_id, e)

    if not section_id:
        async def _empty_stream():
            yield "data: {\"type\":\"error\",\"message\":\"Student section not found\"}\n\n"

        return StreamingResponse(_empty_stream(), media_type="text/event-stream")

    logger.info("SSE stream started for student=%s section=%s", student_id, section_id)

    async def _event_generator():
        last_session_state = {}
        poll_count = 0

        # Try Redis pub/sub first
        if redis_core.redis_client:
            try:
                pubsub = redis_core.redis_client.pubsub()
                await pubsub.subscribe("student:events")
                logger.debug("SSE: Subscribed to student:events for student=%s", student_id)

                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    try:
                        data = json_lib.loads(message.get("data", "{}"))
                        if data.get("section_id") != section_id:
                            continue

                        event_type = data.get("event", "")
                        status = data.get("status", "")
                        event_data = {
                            "session_id": data.get("session_id", ""),
                            "subject_id": data.get("subject_id", ""),
                            "subject_name": data.get("subject_name", ""),
                            "faculty_name": data.get("faculty_name", ""),
                            "section_id": section_id,
                            "department": data.get("department", ""),
                        }

                        sse_type = event_type  # session_created, session_activated, session_ended
                        if sse_type:
                            payload = json_lib.dumps({
                                "type": sse_type,
                                "data": event_data,
                            })
                            yield f"data: {payload}\n\n"

                            if sse_type == "session_ended":
                                last_session_state.pop(data.get("session_id", ""), None)
                            else:
                                last_session_state[data.get("session_id", "")] = {
                                    "type": sse_type,
                                    "data": event_data,
                                }
                    except Exception:
                        continue

                await pubsub.unsubscribe("student:events")
            except Exception as e:
                logger.warning("SSE Redis subscription failed for %s: %s", student_id, e)

        # Fallback: poll Firestore every 3 seconds
        from google.cloud.firestore import FieldFilter

        while True:
            try:
                active_query = (
                    db.collection("sessions")
                    .where(filter=FieldFilter("section_id", "==", section_id))
                    .where(filter=FieldFilter("status", "==", "active"))
                    .limit(5)
                )
                current_sessions = {}
                async for doc in active_query.stream():
                    data = doc.to_dict()
                    status = data.get("status", "")
                    session_id = doc.id
                    prev_state = last_session_state.get(session_id, {}).get("type")

                    if status == "active" and prev_state != "session_activated":
                        event_data = {
                            "session_id": session_id,
                            "subject_id": data.get("subject_id", ""),
                            "subject_name": data.get("subject_name", ""),
                            "faculty_name": data.get("faculty_name", ""),
                            "section_id": section_id,
                        }
                        payload = json_lib.dumps({"type": "session_activated", "data": event_data})
                        yield f"data: {payload}\n\n"
                        last_session_state[session_id] = {"type": "session_activated", "data": event_data}

                    current_sessions[session_id] = True

                # Detect ended sessions (was active, now gone)
                for sid in list(last_session_state.keys()):
                    if sid not in current_sessions:
                        payload = json_lib.dumps({"type": "session_ended", "data": {"session_id": sid}})
                        yield f"data: {payload}\n\n"
                        last_session_state.pop(sid, None)

            except Exception as e:
                logger.warning("SSE Firestore poll error for %s: %s", student_id, e)

            poll_count += 1
            # Keepalive every 15 seconds
            if poll_count % 5 == 0:
                yield ": keepalive\n\n"

            await asyncio.sleep(3)

    return StreamingResponse(_event_generator(), media_type="text/event-stream")


@router.post("/register/initiate")
async def initiate_registration(request: RegistrationInitiateRequest):
    """
    Step 1: Initiate registration with roll number.
    Sends OTP to student email (roll_number@mrcet.ac.in).
    """
    return await StudentRegistrationService.initiate_registration(request.roll_number)


@router.post("/register/verify")
async def verify_registration(request: RegistrationVerifyRequest):
    """
    Step 2: Verify the OTP sent to student email.
    """
    success = await StudentRegistrationService.verify_otp(request.roll_number, request.otp)
    if success:
        return {"status": "success", "message": "OTP verified successfully"}
    return {"status": "error", "message": "Verification failed"}


@router.post("/register/complete")
async def complete_registration(request: RegistrationCompleteRequest):
    """
    Step 3: Set password and bind device ID.
    """
    success = await StudentRegistrationService.complete_registration(
        request.roll_number,
        request.password,
        request.device_info.device_id,
        request.device_info.device_fingerprint,
    )
    if success:
        # Fetch full profile for local storage on mobile device
        profile = await StudentService.get_full_profile(request.roll_number)

        if not profile or "error" in profile:
            return {
                "status": "partial_success",
                "message": "Registration complete, but profile enrichment failed. Please login normally.",
                "profile": None,
            }

        return {
            "status": "success",
            "message": "Registration complete. Device bound.",
            "profile": profile,
        }
    return {"status": "error", "message": "Registration logic failed. Check if OTP was verified."}


@router.post("/register-device")
async def register_device(request: DeviceRegistrationRequest):
    """
    Registers the student's device ID for GPay-style binding.
    """
    success = await DeviceService.register_device(request.student_id, request.device_id)
    if success:
        # Fetch full profile for local storage on mobile device
        profile = await StudentService.get_full_profile(request.student_id)
        return {
            "status": "success",
            "message": "Device registered successfully",
            "profile": profile,
        }
    return {"status": "error", "message": "Registration failed"}


@router.get("/{student_id}/full-profile")
async def get_student_full_profile(student_id: str):
    """
    Get comprehensive student profile including timetable and section details.
    """
    profile = await StudentService.get_full_profile(student_id)
    return profile


@router.get("/timetable", response_model=TimetableResponse)
async def get_student_timetable(
    current_user: UserProfile = Depends(get_current_user),
    date: str = None,
):
    """
    Get student timetable with geofence data for their section.
    Uses JWT for authentication to get section_id automatically.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can access timetable."
        )

    from datetime import datetime as _dt

    from google.cloud.firestore import FieldFilter

    from app.core.firebase import db
    from app.services.timetable_assignment_service import TimetableAssignmentService

    # Get student's section from JWT
    section_id = current_user.section_id
    if not section_id:
        return {"slots": [], "message": "No section assigned to your profile."}

    # Parse date or use today
    if date:
        target_date = _dt.strptime(date, "%Y-%m-%d")
    else:
        target_date = _dt.now()

    day_name = target_date.strftime("%A")

    # Query assignments for student's section and day (new schema)
    try:
        assignments = await TimetableAssignmentService.get_by_section_and_day(section_id, day_name)
    except Exception:
        assignments = []

    if not assignments:
        # Legacy fallback
        query = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .where(filter=FieldFilter("day_of_week", "==", day_name))
        )
        slots = []
        async for doc in query.stream():
            slot_data = doc.to_dict()
            subject_doc = await db.collection("subjects").document(slot_data["subject_id"]).get()
            classroom_doc = await db.collection("classrooms").document(slot_data["classroom_id"]).get()
            section_doc = await db.collection("sections").document(slot_data["section_id"]).get()
            subject_data = subject_doc.to_dict() if subject_doc.exists else {}
            classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}
            section_data = section_doc.to_dict() if section_doc.exists else {}
            slots.append({
                "slot_id": doc.id,
                "subject_id": slot_data["subject_id"],
                "subject_name": subject_data.get("subject_name", "Unknown"),
                "subject_code": subject_data.get("subject_code", ""),
                "section_id": slot_data["section_id"],
                "section_name": section_data.get("section_name", ""),
                "classroom_id": slot_data["classroom_id"],
                "room_number": classroom_data.get("room_number", ""),
                "start_time": slot_data["start_time"],
                "end_time": slot_data["end_time"],
                "is_lab": slot_data.get("is_lab", False),
                "day_of_week": slot_data.get("day_of_week", day_name),
            })
        return {
            "date": target_date.strftime("%Y-%m-%d"),
            "day": day_name,
            "total_classes": len(slots),
            "slots": slots,
        }

    # New schema path
    slots = []
    for a in assignments:
        subject_doc = await db.collection("subjects").document(a.get("subject_id", "")).get()
        classroom_doc = await db.collection("classrooms").document(a.get("classroom_id", "")).get()
        section_doc = await db.collection("sections").document(a.get("section_id", "")).get()
        subject_data = subject_doc.to_dict() if subject_doc.exists else {}
        classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}
        section_data = section_doc.to_dict() if section_doc.exists else {}
        slots.append({
            "slot_id": a.get("id", ""),
            "subject_id": a.get("subject_id", ""),
            "subject_name": subject_data.get("subject_name", "Unknown"),
            "subject_code": subject_data.get("subject_code", ""),
            "section_id": a.get("section_id", ""),
            "section_name": section_data.get("section_name", ""),
            "classroom_id": a.get("classroom_id", ""),
            "room_number": classroom_data.get("room_number", ""),
            "start_time": a.get("start_time", ""),
            "end_time": a.get("end_time", ""),
            "is_lab": a.get("is_lab", False),
            "day_of_week": day_name,
        })

    return {
        "date": target_date.strftime("%Y-%m-%d"),
        "day": day_name,
        "total_classes": len(slots),
        "slots": slots,
    }


# ═══════════════════════════════════════════════════════════════════
# Contract-Aligned Endpoints (Mobile ↔ Server Contract)
# ═══════════════════════════════════════════════════════════════════


def _haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlng / 2) ** 2
    )
    return EARTH_RADIUS_METERS * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _parse_qr_payload(payload_b64: str) -> dict | None:
    """Parse v6.x text-based QR payload.

    Expected format: base64(session_id|timestamp_ms[|t_end][|nonce])
    Returns dict with session_id, t_start, t_end (all in ms).
    """
    try:
        padding = "=" * (-len(payload_b64) % 4)
        decoded = base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8")
        parts = decoded.split("|")
        session_id = parts[0]
        if len(parts) == 2:
            ts = int(parts[1])
            t_start = ts
            t_end = ts + 4000
        elif len(parts) >= 3:
            t_start = int(parts[1])
            t_end = int(parts[2])
            if t_start > 10_000_000_000:
                t_start //= 1000
            if t_end > 10_000_000_000:
                t_end //= 1000
        else:
            return None
        return {"session_id": session_id, "t_start": t_start, "t_end": t_end}
    except Exception:
        return None


def _parse_qr_payload_v7(raw_token: str) -> dict | None:
    """Parse v7.0 binary-packed QR token.

    Format: IATT::<Base64URL(20 bytes)>
    Byte layout:
      [0:6]   sessionIdHash  — SHA256(sessionId)[:6]
      [6:10]  timestampSec   — uint32 BE Unix epoch seconds
      [10:12] nonce          — 2 random bytes
      [12:20] hmac           — HMAC-SHA256(secret, header)[:8]

    Returns dict with: sid_hash_hex, timestamp_sec, nonce_bytes, hmac_bytes, raw_token
    """
    try:
        import struct as _struct

        prefix = "IATT::"
        if not raw_token.startswith(prefix):
            return None

        b64_payload = raw_token[len(prefix):]
        # Restore padding
        while len(b64_payload) % 4 != 0:
            b64_payload += "="

        raw = base64.urlsafe_b64decode(b64_payload)
        if len(raw) != 20:
            return None

        sid_hash = raw[0:6]
        ts = _struct.unpack(">I", raw[6:10])[0]
        nonce = raw[10:12]
        provided_hmac = raw[12:20]

        return {
            "sid_hash": sid_hash,
            "sid_hash_hex": sid_hash.hex(),
            "timestamp_sec": ts,
            "t_start_ms": ts * 1000,
            "t_end_ms": (ts + 4) * 1000,  # 4-second window
            "nonce": nonce,
            "hmac": provided_hmac,
            "header": raw[0:12],
            "raw_token": raw_token,
        }
    except Exception:
        return None


def _make_error(status_code: str, message: str, timestamp: int | None = None) -> dict:
    return {
        "success": False,
        "message": message,
        "status": status_code,
    }


@router.get("/nonce", response_model=NonceResponse)
async def get_nonce():
    """
    Issue a one-time anti-replay nonce for online scans.

    Contract: GET /api/v1/student/nonce
    """
    nonce = secrets.token_hex(32)
    return NonceResponse(nonce=nonce)


@router.get("/enrollment/challenge", response_model=ChallengeResponse)
async def get_enrollment_challenge():
    """
    Provide a nonce for KeyStore attestation.

    Contract: GET /api/v1/student/enrollment/challenge
    """
    challenge = secrets.token_hex(32)
    return ChallengeResponse(challenge=challenge)


@router.post("/enrollment", response_model=EnrollmentContractResponse)
async def enrollment_contract(
    request: EnrollmentContractRequest,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Register the phone's hardware-backed ECDSA public key for identity binding.

    Contract: POST /api/v1/student/enrollment

    Wraps the internal /keystore/enroll endpoint with contract-aligned field names.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only students can enroll keys."
        )

    result = await KeystoreService.enroll(
        roll_number=current_user.id,
        public_key_der_b64=request.public_key,
        attestation_blob_b64=request.attestation or "",
        platform="android",
        device_id="",
        device_fingerprint="",
        monotonic_anchor_ms=int(time.time() * 1000),
    )

    return EnrollmentContractResponse(
        status=result.get("status", "enrolled"),
        key_id=result.get("key_id", ""),
        message=result.get("message", ""),
        enrolled_at=result.get("enrolled_at", int(time.time() * 1000)),
    )


@router.post("/attendance/verify")
async def verify_attendance_contract(
    request: AttendanceVerifyContractRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    x_device_id: str | None = Header(None, alias="X-Device-ID"),
    x_device_fingerprint: str | None = Header(None, alias="X-Device-Fingerprint"),
):
    """
    Submit an attendance scan. This is Gate B — the server makes the final
    cryptographic and time decision.

    Contract: POST /api/v1/student/attendance/verify

    Validation Pipeline (executed in order, fail-fast):
      1. HMAC Verification
      2. Strict Time Window
      3. Anti-Replay Cache
      4. Monotonic Progression
      5. Geofence Check
      6. Device Integrity Check
      7. Idempotency Check
      8. Mark Attendance
    """
    now_ms = int(time.time() * 1000)

    # ── Step 0: Idempotency Check (before any processing) ──────────
    if idempotency_key:
        acquired, cached_response, is_in_progress = await IdempotencyService.acquire_or_get_cached(
            idempotency_key
        )
        if cached_response:
            return cached_response
        if is_in_progress:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"detail": "Request already in progress. Retry later."},
            )
    else:
        acquired = True

    try:
        # ── Format Detection ──────────────────────────────────────────
        # v7.0: IATT::<Base64URL(20 bytes)> = 33 chars
        # v6.x: IATT::<base64>::<hex64>       = ~86 chars
        full_token = f"IATT::{request.qr_payload}" if not request.qr_payload.startswith("IATT::") else request.qr_payload
        is_v7 = len(full_token) == 33

        if is_v7:
            # ── v7.0 Binary-Packed Format ─────────────────────────────
            from app.utils.totp_validator import TOTPValidator

            v7_parsed = _parse_qr_payload_v7(full_token)
            if not v7_parsed:
                result = _make_error("INVALID_TOKEN_FORMAT", "v7.0 QR payload could not be decoded")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            # Resolve session_id from sid_hash reverse index
            sid_hash_hex = v7_parsed["sid_hash_hex"]
            session_id = None
            if redis_core.redis_client:
                session_id_raw = await redis_core.redis_client.get(f"v7:sid_hash:{sid_hash_hex}")
                if session_id_raw:
                    session_id = session_id_raw.decode() if isinstance(session_id_raw, bytes) else session_id_raw

            if not session_id:
                # Fallback: scan all active sessions (rare — Redis miss)
                logger.warning("v7.0 sid_hash lookup miss: %s — falling back to Firestore scan", sid_hash_hex)
                target_hash = v7_parsed["sid_hash"]
                from google.cloud.firestore import FieldFilter
                active_query = (
                    db.collection("sessions")
                    .where(filter=FieldFilter("status", "==", "active"))
                    .limit(100)
                )
                async for doc in active_query.stream():
                    doc_hash = hashlib.sha256(doc.id.encode("utf-8")).digest()[:6]
                    if doc_hash == target_hash:
                        session_id = doc.id
                        # Update Redis to prevent future misses
                        if redis_core.redis_client:
                            await redis_core.redis_client.set(f"v7:sid_hash:{sid_hash_hex}", session_id, ex=7200)
                        break

            if not session_id:
                result = _make_error("SESSION_NOT_FOUND", "No active session matches QR token")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            # Look up session secret from L1/L2 cache
            from app.core.session_cache import get_session_hset

            session_data = await get_session_hset(session_id, redis_core.redis_client)

            half1 = session_data.get("session_secret_half1") if session_data else None
            hw_id = session_data.get("hardware_id") if session_data else None

            if not half1 or not hw_id:
                # Fallback to Firestore if Redis is missing the secret
                session_snap = await db.collection("sessions").document(session_id).get()
                if session_snap.exists:
                    s_data = session_snap.to_dict()
                    f_half1 = s_data.get("session_secret_half1")
                    f_hw_id = s_data.get("hardware_id")
                    if f_half1 and f_hw_id:
                        full_secret = TOTPValidator.derive_full_secret(f_half1, f_hw_id)
                    else:
                        result = _make_error("SESSION_MISCONFIGURED", "Session secret not available")
                        if idempotency_key and acquired:
                            await IdempotencyService.store_result(idempotency_key, result)
                        return result
                else:
                    result = _make_error("SESSION_NOT_FOUND", "Session not found")
                    if idempotency_key and acquired:
                        await IdempotencyService.store_result(idempotency_key, result)
                    return result
            else:
                full_secret = TOTPValidator.derive_full_secret(half1, hw_id)

            # Verify HMAC over binary header (12 bytes)
            expected_hmac = hmac.new(
                full_secret.encode("utf-8"),
                v7_parsed["header"],
                hashlib.sha256,
            ).digest()[:8]

            if not hmac.compare_digest(v7_parsed["hmac"], expected_hmac):
                result = _make_error("HMAC_MISMATCH", "QR signature does not match (v7.0)")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            # ── Step 2: Strict Time Window (v7.0 — 4-second window) ────
            t_start_ms = v7_parsed["t_start_ms"]
            t_end_ms = v7_parsed["t_end_ms"]
            if now_ms < t_start_ms or now_ms > t_end_ms:
                result = _make_error("TOKEN_EXPIRED", "QR token outside acceptance window")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            resolved_session_id = session_id
            signing_session_id = sid_hash_hex # Phone signs the hash for v7.0

        else:
            # ── v6.x Text-Based Format ────────────────────────────────
            from app.utils.totp_validator import TOTPValidator

            resolved_session_id = request.session_id
            signing_session_id = resolved_session_id

            from app.core.session_cache import get_session_hset

            session_data = await get_session_hset(resolved_session_id, redis_core.redis_client)
            half1 = session_data.get("session_secret_half1") if session_data else None
            hw_id = session_data.get("hardware_id") if session_data else None

            if half1 and hw_id:
                full_secret = TOTPValidator.derive_full_secret(half1, hw_id)
                computed_hmac = hmac.new(
                    full_secret.encode("utf-8"),
                    request.qr_payload.encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                hmac_valid = hmac.compare_digest(computed_hmac, request.qr_signature)
            else:
                hmac_valid = False

            if not hmac_valid:
                result = _make_error("HMAC_MISMATCH", "QR signature does not match (v6.x)")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            # ── Step 2: Strict Time Window ────────────────────────────
            payload = _parse_qr_payload(request.qr_payload)
            if not payload:
                result = _make_error("INVALID_TOKEN_FORMAT", "QR payload could not be decoded")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            t_start = payload["t_start"]
            t_end = payload["t_end"]
            if not (t_start <= now_ms <= t_end):
                result = _make_error("TOKEN_EXPIRED", "QR token has expired")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

            # Validate session_id in QR matches request
            if payload["session_id"] != resolved_session_id:
                result = _make_error("IDENTITY_MISMATCH", "Session ID mismatch in QR payload")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

        # ── Step 3: Anti-Replay Cache ─────────────────────────────────
        nonce = request.nonce
        if not nonce:
            nonce = hashlib.sha256(
                f"{request.qr_payload}|{request.qr_signature or ''}".encode()
            ).hexdigest()

        if redis_core.redis_client:
            replay_key = f"attendance_replay:{resolved_session_id}:{nonce}"
            replay_stored = await redis_core.redis_client.set(replay_key, request.student_id, nx=True)
            if not replay_stored:
                result = _make_error("DUPLICATE_SCAN", "This scan has already been processed")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result
            await redis_core.redis_client.expire(replay_key, 3600)

        # ── Step 4: Monotonic Progression ─────────────────────────────
        if request.monotonic_timestamp is not None:
            try:
                from app.services.monotonic_service import MonotonicService

                monotonic_result = await MonotonicService.verify(
                    roll_number=request.student_id,
                    monotonic_timestamp_ms=request.monotonic_timestamp,
                    reboot_seq=request.reboot_seq or 0,
                    platform="android",
                    ingress_time_ms=now_ms,
                    client_timestamp_ms=request.timestamp,
                    was_offline=request.is_offline,
                )
                if not monotonic_result.get("valid", False):
                    logger.warning(
                        "Monotonic drift: student=%s drift=%.0fms",
                        request.student_id, monotonic_result.get("drift_ms", 0),
                    )
                    result = _make_error("SUSPICIOUS", "Clock drift detected — flagged for audit", now_ms)
                    result["trust_score"] = 0
                    result["flags"] = ["MONOTONIC_DRIFT"]
                    if idempotency_key and acquired:
                        await IdempotencyService.store_result(idempotency_key, result)
                    return result
            except Exception as e:
                logger.warning("Monotonic check failed for %s: %s", request.student_id, e)
                result = _make_error("SUSPICIOUS", f"Monotonic check error: {e}", now_ms)
                result["trust_score"] = 0
                result["flags"] = ["MONOTONIC_ERROR"]
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

        # ── Step 5: Geofence Check ────────────────────────────────────
        from app.core.geofence import fetch_room_geofence

        session_doc = await db.collection("sessions").document(resolved_session_id).get()
        if not session_doc.exists:
            result = _make_error("SESSION_NOT_FOUND", "Session not found")
            if idempotency_key and acquired:
                await IdempotencyService.store_result(idempotency_key, result)
            return result

        session_data = session_doc.to_dict()
        room_id = session_data.get("room_id")
        
        # ── Step 5.5: Trust Evaluation (v7.0 Signals) ──────────────────
        from app.services.trust_engine import TrustEngine
        
        geo = session_data.get("geofence") or {}
        t3_data = {
            "t3_lat": request.t3_lat,
            "t3_lng": request.t3_lng,
            "t3_acc": request.t3_acc,
            "anchor_step_count": request.anchor_step_count,
            "pedometer_delta": request.pedometer_delta,
            "t3_timestamp_ms": request.t3_timestamp_ms,
            "shadow_trail": request.shadow_trail,
        }
        
        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=True,
            proximity_data={
                "gps": {
                    "latitude": request.gps_latitude,
                    "longitude": request.gps_longitude,
                    "accuracy": request.gps_accuracy,
                },
                "shadow_trail": request.shadow_trail or [],
            },
            expected_context={
                "room_id": room_id,
                "latitude": geo.get("lat"),
                "longitude": geo.get("lng"),
                "radius_meters": geo.get("radius", 40),
            },
            was_offline=request.is_offline,
            t3_data=t3_data,
        )
        
        if trust_result["status"] == "REJECT":
            result = _make_error(trust_result.get("flags", ["TRUST_REJECTED"])[0], "Attendance rejected by trust engine")
            result["trust_score"] = trust_result["score"]
            result["flags"] = trust_result["flags"]
            if idempotency_key and acquired:
                await IdempotencyService.store_result(idempotency_key, result)
            return result

        # ── Step 6: Device Integrity Check ────────────────────────────
        if redis_core.redis_client:
            compromised_key = f"pill:rate:{request.device_fingerprint}"
            is_compromised = await redis_core.redis_client.exists(compromised_key)
            if is_compromised:
                result = _make_error("DEVICE_BLACKLISTED", "Device fingerprint found in compromised list")
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

        if request.keystore_public_key and request.crypto_signature:
            try:
                from cryptography.exceptions import InvalidSignature
                from cryptography.hazmat.primitives import hashes, serialization
                from cryptography.hazmat.primitives.asymmetric import ec

                pub_key_bytes = base64.b64decode(request.keystore_public_key)
                public_key = serialization.load_der_public_key(pub_key_bytes)
                sig_bytes = base64.b64decode(request.crypto_signature)

                # WYSIWIS: Verify against the exact string sent by the phone
                if request.signed_payload_string:
                    payload_to_verify = request.signed_payload_string.encode("utf-8")
                    
                    # Security Audit: Ensure the signed string content matches the JSON fields
                    parts = request.signed_payload_string.split('|')
                    if len(parts) >= 6:
                        s_sid, s_uid, s_nonce, s_lat, s_lng, s_mono = parts[:6]
                        
                        # Validate session ID (either full or hash)
                        if s_sid != signing_session_id:
                            raise ValueError("Signed session ID mismatch")
                        
                        # Validate UID
                        if s_uid != request.student_id:
                            raise ValueError("Signed UID mismatch")
                        
                        # Validate Nonce
                        if s_nonce != (nonce or ""):
                            raise ValueError("Signed Nonce mismatch")
                            
                        # Validate GPS (loose float comparison)
                        if abs(float(s_lat) - request.gps_latitude) > 0.0001:
                            raise ValueError("Signed Latitude mismatch")
                        if abs(float(s_lng) - request.gps_longitude) > 0.0001:
                            raise ValueError("Signed Longitude mismatch")
                else:
                    # Legacy fallback reconstruction
                    nonce_val = nonce or ""
                    payload_to_verify = (
                        f"{signing_session_id}|{request.student_id}|{nonce_val}"
                        f"|{request.gps_latitude}|{request.gps_longitude}"
                        f"|{request.monotonic_timestamp or 0}"
                    ).encode("utf-8")

                public_key.verify(sig_bytes, payload_to_verify, ec.ECDSA(hashes.SHA256()))
            except (InvalidSignature, Exception) as e:
                logger.warning("ECDSA signature mismatch for %s: %s", request.student_id, e)
                result = _make_error("INVALID_SIGNATURE", f"Crypto signature verification failed: {e}")
                result["flags"] = ["SIGNATURE_MISMATCH"]
                if idempotency_key and acquired:
                    await IdempotencyService.store_result(idempotency_key, result)
                return result

        # ── Step 7: Store Idempotency Result (pre-commit cache) ──────
        attendance_id = f"att_{request.student_id}_{resolved_session_id}_{int(time.time())}"
        trust_score = trust_result["score"]
        flags = trust_result.get("flags", [])
        if request.is_offline:
            flags.append("OFFLINE_SCAN")

        success_response = AttendanceVerifyContractResponse(
            success=True,
            message="Attendance marked",
            attendance_id=attendance_id,
            status=trust_result["status"],
            trust_score=trust_score,
            flags=flags,
        ).model_dump()

        if idempotency_key and acquired:
            await IdempotencyService.store_result(idempotency_key, success_response)

        # ── Step 8: Mark Attendance ────────────────────────────────────
        attendee_payload = {
            "student_id": request.student_id,
            "student_name": request.student_name or "",
            "timestamp": SERVER_TIMESTAMP,
            "status": trust_result["status"],
            "trust_score": trust_score,
            "gps_latitude": request.gps_latitude,
            "gps_longitude": request.gps_longitude,
            "gps_accuracy": request.gps_accuracy,
            "device_fingerprint": request.device_fingerprint,
            "monotonic_timestamp": request.monotonic_timestamp,
            "nonce": nonce,
            "biometric_verified": request.biometric_verified,
            "trust_flags": flags,
            "t3_lat": request.t3_lat,
            "t3_lng": request.t3_lng,
            "t3_acc": request.t3_acc,
            "anchor_step_count": request.anchor_step_count,
            "pedometer_delta": request.pedometer_delta,
            "t3_timestamp_ms": request.t3_timestamp_ms,
            "shadow_trail": request.shadow_trail,
        }

        # Broadcast the attendance event via WebSockets instead of writing to subcollection
        try:
            from app.services.websocket_manager import manager
            await manager.broadcast_to_room(
                room_id=f"session_{resolved_session_id}",
                message={
                    "type": "ATTENDANCE_MARKED",
                    "student_id": request.student_id,
                    "studentName": request.student_name or "Unknown Student",
                    "status": "PRESENT",
                    "trust_score": trust_score,
                    "recorded_at": datetime.now(UTC).isoformat(),
                }
            )
        except Exception as ws_err:
            logger.warning("WebSocket broadcast failed in verify_attendance_contract: %s", ws_err)

        now_ms = int(time.time() * 1000)
        student_attendance_payload = {
            **attendee_payload,
            "session_id": resolved_session_id,
            "course_id": session_data.get("subject_id", ""),
            "subject_name": session_data.get("subject_name", ""),
            "is_offline": request.is_offline,
            "idempotency_key": idempotency_key or "",
            "marked_at": SERVER_TIMESTAMP,
            "recorded_at_ms": now_ms,
        }

        await db.collection("student_attendance") \
            .document(attendance_id) \
            .set(student_attendance_payload)

        # ── PendingAudit: offline scans need re-verification ──────────
        # The hourly audit job reads from PendingAudit, promotes to PRESENT
        # if all checks pass, or marks REJECTED/ESCALATED otherwise.
        # The attendance_doc_id lets the audit job update the main record.
        if trust_result["status"] == "PENDING_AUDIT":
            pending_id = f"{request.student_id}_{resolved_session_id}"
            await db.collection("PendingAudit").document(pending_id).set({
                "student_id": request.student_id,
                "session_id": resolved_session_id,
                "status": "PENDING_AUDIT",
                "trust_score": trust_score,
                "flags": flags,
                "device_fingerprint": request.device_fingerprint,
                "scan_coordinates": {
                    "lat": request.gps_latitude,
                    "lng": request.gps_longitude,
                },
                "gps_accuracy": request.gps_accuracy,
                "was_offline": True,
                "attendance_doc_id": attendance_id,
                "recorded_at_ms": now_ms,
                "monotonic_timestamp_ms": request.monotonic_timestamp,
                "platform": "android",
                "client_timestamp_ms": request.timestamp,
                "keystore_public_key": request.keystore_public_key,
                "crypto_signature": request.crypto_signature,
                "signed_payload_string": request.signed_payload_string,
                "nonce": nonce,
                "gate0_signed": request.keystore_public_key is not None,
            })

        logger.info(
            "Attendance marked: %s in %s (trust=%.2f, offline=%s)",
            request.student_id, resolved_session_id, trust_score, request.is_offline,
        )

        return success_response

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Attendance verify failed for %s: %s", request.student_id, e)
        if idempotency_key and acquired:
            await IdempotencyService.release_on_failure(idempotency_key)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "success": False,
                "message": "Internal server error",
                "status": "INTERNAL_ERROR",
            },
        )
