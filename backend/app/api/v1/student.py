"""
Student API routes - placeholders for Phase 4
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile
from app.schemas.student_schema import (
    AttendanceSubmissionRequest,
    AttendanceVerifyRequest,
    DeviceRegistrationRequest,
    RegistrationCompleteRequest,
    RegistrationInitiateRequest,
    RegistrationVerifyRequest,
    TimetableResponse,
)
from app.services.device_service import DeviceService
from app.services.reactive_attendance_service import ReactiveAttendanceService
from app.services.student_registration_service import StudentRegistrationService
from app.services.idempotency_service import IdempotencyService
from app.services.student_service import StudentService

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
    request: AttendanceVerifyRequest,
    http_request: Request,
    current_user: UserProfile = Depends(get_current_user),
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
    # Both student_id and current_user.email are now emails (lowercase)
    if request.student_id != current_user.email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student ID mismatch. You can only mark attendance for yourself.",
        )

    # ──────────────────────────────────────────────────────────────────────────
    # IDEMPOTENCY GATE
    # Must come AFTER auth (so unauthenticated callers cannot poison the cache)
    # and BEFORE any expensive work (so retries are O(1) Redis reads).
    #
    # Key scoping: the raw client key is prefixed with the authenticated UID so
    # an attacker who guesses a victim's idempotency key cannot inject a "REJECT"
    # into that student's slot. The namespace belongs only to the token owner.
    # ──────────────────────────────────────────────────────────────────────────
    idem_key = http_request.headers.get("Idempotency-Key")
    if idem_key:
        scoped_key = f"{current_user.id}:{idem_key}"
        acquired, cached, in_progress = await IdempotencyService.acquire_or_get_cached(
            scoped_key,
        )
        if cached is not None:
            # Replay the exact response produced by the first successful call.
            return JSONResponse(content=cached)
        if in_progress:
            # Race B: another worker is already processing this key. Return 409
            # immediately so the Hive queue's markFailed path keeps the entry
            # and retries after its backoff instead of blocking here.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error_code": "RETRY_LATER",
                    "message": "Your submission is already being processed. Please retry shortly.",
                },
            )
        # acquired == True: first arrival, fall through and process normally.
    else:
        scoped_key = None

    # Reconstruct the IATT::payload::signature token from the decomposed parts
    # (or accept the legacy `scanned_token` directly).
    try:
        scanned_token = request.reconstruct_token()
    except ValueError as exc:
        # Deterministic 4xx — cache so retries don't burn a parse cycle.
        if scoped_key:
            await IdempotencyService.store_result(
                scoped_key,
                {"error_code": "INVALID_QR_FORMAT", "message": str(exc)},
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    # Use student name from JWT profile if not supplied in the request body.
    student_name = request.student_name or current_user.name or current_user.id

    # Edge-Timestamping: pull the ingress time captured by the middleware in
    # main.py (the exact ms the network packet hit the server, *before* any
    # FastAPI/Uvicorn queue lag). This timestamp is what the validator should
    # use to measure drift, so a slow handler doesn't fail an on-time scan.
    ingress_seconds = getattr(http_request.state, "ingress_time", None)
    ingress_time_ms = int(ingress_seconds * 1000) if ingress_seconds else None

    try:
        result = await ReactiveAttendanceService.verify_attendance(
            session_id=request.session_id,
            student_id=request.student_id,
            student_name=student_name,
            scanned_token=scanned_token,
            grid_index=request.grid_index,
            # Spatial Auth (v6.1) — Trust Engine inputs
            gps_latitude=request.gps_latitude,
            gps_longitude=request.gps_longitude,
            gps_accuracy=request.gps_accuracy,
            device_fingerprint=request.device_fingerprint,
            client_timestamp_ms=request.timestamp,
            is_offline=request.is_offline,
            biometric_verified=request.biometric_verified,
            integrity_token=request.integrity_token,
            integrity_nonce=request.integrity_nonce,
            ingress_time_ms=ingress_time_ms,
        )
    except HTTPException as exc:
        if scoped_key:
            if 400 <= exc.status_code < 500:
                # Deterministic 4xx (HMAC mismatch, token expired, trust
                # rejected) — cache so retries are free and the Hive queue's
                # "drop terminal rejections" branch fires immediately.
                detail = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
                await IdempotencyService.store_result(
                    scoped_key,
                    {"_status_code": exc.status_code, **detail},
                )
            else:
                # 5xx is transient — free the slot so the queue can retry
                # once the server recovers.
                await IdempotencyService.release_on_failure(scoped_key)
        raise
    except Exception:
        # Uncaught server bug — always release so the client can retry after
        # the fix ships.
        if scoped_key:
            await IdempotencyService.release_on_failure(scoped_key)
        raise

    # Cache the successful result before returning it.
    if scoped_key:
        await IdempotencyService.store_result(scoped_key, result)
    return result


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

    # Query slots for student's section and day
    query = (
        db.collection("timetable_slots")
        .where(filter=FieldFilter("section_id", "==", section_id))
        .where(filter=FieldFilter("day_of_week", "==", day_name))
    )

    slots = []
    async for doc in query.stream():
        slot_data = doc.to_dict()
        
        # Fetch related details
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
