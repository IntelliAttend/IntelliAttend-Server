"""
Student API routes - placeholders for Phase 4
"""

import asyncio
import json
import logging
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.core import redis as redis_core
from app.core.security import get_current_user, validate_device
from app.schemas.auth_schema import UserProfile
from app.schemas.keystore_schema import (
    KeystoreEnrollRequest,
    KeystoreEnrollResponse,
    KeystoreStatusResponse,
)
from app.schemas.poison_pill_schema import (
    PoisonPillRequest,
    PoisonPillResponse,
)
from app.schemas.student_schema import (
    AttendanceSubmissionRequest,
    AttendanceVerifyRequest,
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
from app.services.keystore_service import KeystoreService
from app.services.poison_pill_service import PoisonPillService
from app.services.reactive_attendance_service import ReactiveAttendanceService
from app.services.student_registration_service import StudentRegistrationService
from app.services.student_service import StudentService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/mark-attendance")
async def mark_attendance(
    request: AttendanceSubmissionRequest, current_user: UserProfile = Depends(get_current_user)
):
    """
    Mark attendance using the "Trust & Stream" Reactive Ideology.
    1. Verifies ID Token (via get_current_user)
    2. Validates TOTP (via Python Backend)
    3. Calculates Trust Score
    4. Triggers Magic Sync (Firestore Stream)
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only students can mark attendance."
        )

    # Transform Pydantic to Dict for the service
    location_dict = {
        "gps": request.location_data.gps.model_dump() if request.location_data.gps else None,
    }

    device_dict = request.device_info.model_dump()

    return await ReactiveAttendanceService.mark_attendance(
        session_id=request.session_id,
        student_id=current_user.id,
        qr_token=request.qr_token,
        location_data=location_dict,
        device_info=device_dict,
        is_offline=request.is_offline,
    )


@router.post("/attendance/verify")
async def verify_attendance(
    request: AttendanceVerifyRequest, current_user: UserProfile = Depends(get_current_user)
):
    """
    Protocol v6.0: Secure QR Token Verification.
    1. Validates HMAC signature with session secret.
    2. Checks 7-second time window (Drift check).
    3. Triggers real-time sync via ReactiveAttendanceService.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only students can mark attendance."
        )

    # Security: Ensure student is marking for themselves
    if request.student_id.upper() != current_user.id.upper():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student ID mismatch. You can only mark attendance for yourself.",
        )

    return await ReactiveAttendanceService.verify_attendance(
        session_id=request.session_id,
        student_id=request.student_id,
        student_name=request.student_name,
        scanned_token=request.scanned_token,
        grid_index=request.grid_index,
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
        db.collection("ActiveSessions")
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
    }

    return {"session": safe_session, "message": "Active session found."}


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
async def register_device(
    request: DeviceRegistrationRequest,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Registers the student's device ID for GPay-style binding.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can register devices.",
        )
    if current_user.id.upper() != request.student_id.upper():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only register a device for your own account.",
        )
    success = await DeviceService.register_device(request.student_id, request.device_id)
    if success:
        profile = await StudentService.get_full_profile(request.student_id)
        return {
            "status": "success",
            "message": "Device registered successfully",
            "profile": profile,
        }
    return {"status": "error", "message": "Registration failed"}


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

    from datetime import datetime
    from google.cloud.firestore import FieldFilter
    from app.core.firebase import db

    # Get student's section from JWT
    section_id = current_user.section_id
    if not section_id:
        return {"slots": [], "message": "No section assigned to your profile."}

    # Parse date or use today
    if date:
        target_date = datetime.strptime(date, "%Y-%m-%d")
    else:
        target_date = datetime.now()

    day_name = target_date.strftime("%A")

    from app.services.academic.timetable_assignment_service import TimetableAssignmentService
    from app.core.config import settings

    # Try new schema first
    try:
        new_assignments = await TimetableAssignmentService.get_by_section_and_day(section_id, day_name)
    except Exception as e:
        import logging
        logging.getLogger(__name__).debug("New schema student timetable query failed: %s", e)
        new_assignments = []

    all_slots = []
    if new_assignments:
        all_slots = new_assignments
    elif settings.LEGACY_FALLBACK_ENABLED:
        # Query slots for student's section and day (legacy fallback)
        query = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .where(filter=FieldFilter("day_of_week", "==", day_name))
        )
        async for doc in query.stream():
            slot_data = doc.to_dict()
            slot_data["id"] = doc.id
            all_slots.append(slot_data)

    slots = []
    from app.core.doc_cache import get_cached_doc
    import asyncio

    # Optimization: parallel fetch subject, classroom, section details
    for slot_data in all_slots:
        sub_id = slot_data.get("subject_id")
        cls_id = slot_data.get("classroom_id")
        sec_id = slot_data.get("section_id")

        details_tasks = [
            get_cached_doc("subjects", sub_id) if sub_id else asyncio.sleep(0, result=None),
            get_cached_doc("classrooms", cls_id) if cls_id else asyncio.sleep(0, result=None),
            get_cached_doc("sections", sec_id) if sec_id else asyncio.sleep(0, result=None),
        ]
        details_results = await asyncio.gather(*details_tasks)

        subject_data = details_results[0] if details_results[0] else {}
        classroom_data = details_results[1] if details_results[1] else {}
        section_data = details_results[2] if details_results[2] else {}

        slots.append({
            "slot_id": slot_data.get("id") or slot_data.get("slot_id", ""),
            "subject_id": sub_id or "",
            "subject_name": subject_data.get("subject_name") or subject_data.get("name", "Unknown"),
            "subject_code": subject_data.get("subject_code") or subject_data.get("code", ""),
            "section_id": sec_id or "",
            "section_name": section_data.get("section_name", ""),
            "classroom_id": cls_id or "",
            "room_number": classroom_data.get("room_number", ""),
            "start_time": slot_data.get("start_time", ""),
            "end_time": slot_data.get("end_time", ""),
            "is_lab": bool(slot_data.get("is_lab", False)),
            "day_of_week": slot_data.get("day_of_week", day_name),
        })

    return {
        "date": target_date.strftime("%Y-%m-%d"),
        "day": day_name,
        "total_classes": len(slots),
        "slots": slots,
    }


@router.get("/hydrate")
async def hydrate_student_device(
    current_user: UserProfile = Depends(validate_device),
):
    """
    Unified device hydration endpoint (PostgreSQL + Redis).

    Returns the student's full timetable, slot definitions, and personal
    metrics in a single call, orchestrated by StudentBootstrapService.
    Client uses the manifest_hash as an ETag for cache-first behavior.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can hydrate."
        )

    section_id = current_user.section_id
    if not section_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No section assigned to your profile.",
        )

    from app.services.student_bootstrap_service import StudentBootstrapService
    import hashlib
    import json as json_module

    service = StudentBootstrapService()
    hydration_data = await service.get_hydration_data(current_user.id, section_id)

    personal_metrics = hydration_data.get("personal_metrics", {})
    timetable_data = hydration_data.get("timetable_slots", [])

    # ── Compute manifest hash ─────────────────────────────────────
    hash_input = json_module.dumps(hydration_data, sort_keys=True, default=str)
    manifest_hash = hashlib.sha256(hash_input.encode()).hexdigest()[:32]

    return {
        "manifest_hash": manifest_hash,
        "section_id": section_id,
        "timetable_slots": timetable_data,
        "slot_definitions": {},
        "personal_metrics": personal_metrics,
        "section_info": {
            "section_id": section_id,
            "total_timetable_slots": len(timetable_data),
        },
    }
