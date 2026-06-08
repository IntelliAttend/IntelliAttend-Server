"""
Admin API - Institutional Onboarding and Management
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from google.cloud.firestore_v1.base_query import FieldFilter

from app.core.constants import SessionStatus
from app.core.security import get_current_user, role_checker
from app.schemas.admin_schema import (
    AcademicAssignmentRequest,
    BlockCreate,
    CancellationRequest,
    DatabaseSnapshot,
    DepartmentCreate,
    DepartmentResponse,
    DeviceSwapRequest,
    FacultyOnboarding,
    InstitutionOnboarding,
    RoomOnboarding,
    SectionCreate,
    SmartBoardStatusUpdate,
    StudentOnboarding,
    SubjectCreate,
    SubstitutionRequest,
)
from app.schemas.auth_schema import UserProfile
from app.schemas.security_schema import (
    AccountRecoveryRequest,
    AdminPasswordResetRequest,
    ForceClearRequest,
    RevokeDeviceRequest,
    RevokeUserSessionRequest,
)
from app.services.admin_service import AdminService
from app.services.auth_service import AuthService  # For role checking if needed
from app.services.key_manager_service import KeyManagerService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/institutions", response_model=dict[str, str])
async def onboard_institution(
    data: InstitutionOnboarding,
    current_user: UserProfile = Depends(role_checker(["super_admin"])),
):
    """Register a new institution (creates a campus)"""
    try:
        inst_id = await AdminService.onboard_institution(data)
        return {"success": "True", "institution_id": inst_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/departments", response_model=dict[str, str])
async def create_department(
    dept: DepartmentCreate,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Register a new department"""
    try:
        dept_id = await AdminService.create_department(dept)
        return {"success": "True", "department_id": dept_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/departments", response_model=list[DepartmentResponse])
async def list_departments(
    institution_id: str | None = None,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """List all departments"""
    departments = await AdminService.list_departments(institution_id)
    return departments


@router.post("/students", response_model=dict[str, str])
async def onboard_student(
    data: StudentOnboarding,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Onboard a student and create auth record"""
    try:
        roll_number = await AdminService.onboard_student(data)
        return {"success": "True", "roll_number": roll_number}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faculty", response_model=dict[str, str])
async def onboard_faculty(
    data: FacultyOnboarding,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Onboard a faculty member"""
    try:
        faculty_email = await AdminService.onboard_faculty(data)
        return {"success": "True", "faculty_email": faculty_email}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/students", response_model=list[dict])
async def list_students(limit: int = 100, current_user: Any = Depends(get_current_user)):
    """List all students"""
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return await AdminService.list_students(limit)


@router.get("/faculty", response_model=list[dict])
async def list_faculty(limit: int = 100, current_user: Any = Depends(get_current_user)):
    """List all faculty members"""
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return await AdminService.list_faculty(limit)


@router.post("/infrastructure/rooms", response_model=dict[str, str])
async def register_room(
    data: RoomOnboarding,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin", "infrastructure_admin"])),
):
    """Register a room with basic details"""
    try:
        room_id = await AdminService.register_room_complete(data)
        return {"success": "True", "room_id": room_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/infrastructure/blocks", response_model=dict[str, str])
async def create_block(
    data: BlockCreate,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin", "infrastructure_admin"])),
):
    """Register a physical block"""
    try:
        block_id = await AdminService.create_block(data)
        return {"success": "True", "block_id": block_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/academic/sections", response_model=dict[str, str])
async def create_section(
    data: SectionCreate,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Register an academic section"""
    try:
        section_id = await AdminService.create_section(data)
        return {"success": "True", "section_id": section_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/academic/subjects", response_model=dict[str, str])
async def create_subject(
    data: SubjectCreate,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Register an academic subject/course"""
    try:
        subject_id = await AdminService.create_subject(data)
        return {"success": "True", "subject_id": subject_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/snapshot", response_model=DatabaseSnapshot)
async def get_database_snapshot(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Get a complete overview of all hierarchical data"""
    try:
        return await AdminService.get_snapshot()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/recovery/permit-device-swap")
async def permit_device_swap(
    data: DeviceSwapRequest, current_user: Any = Depends(get_current_user)
):
    """
    Administrative Action: Permit a user to swap devices immediately.
    Bypasses the 48-hour cooldown for 1 hour.
    """
    # Authorization: Ensure actor is admin or super_admin
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Only administrators can permit device swaps.")

    success = await AdminService.permit_device_swap(data.identifier, current_user.id)
    if success:
        return {
            "success": True,
            "message": f"Device swap permitted for {data.identifier}. They can now register a new device.",
        }

    raise HTTPException(status_code=404, detail="User not found.")


@router.post("/academic/assign-faculty")
async def assign_faculty(
    data: AcademicAssignmentRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Bind a faculty member to a specific subject and section"""
    from app.services.academic_assignment_service import AcademicAssignmentService

    success = await AcademicAssignmentService.assign_faculty_to_subject(
        data.faculty_id, data.subject_id, data.section_id, data.is_primary
    )
    if success:
        return {"success": True, "message": "Faculty assigned successfully."}
    raise HTTPException(status_code=400, detail="Assignment failed. Verify IDs.")


@router.post("/timetable/slot")
async def create_timetable_slot(
    data: dict,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Create a validated timetable slot with conflict detection"""
    try:
        slot_id = await AdminService.create_timetable_slot(data)
        return {"success": True, "slot_id": slot_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/timetable/master")
async def get_master_timetable(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Get the full institutional weekly schedule"""
    from app.services.schedule_service import ScheduleService

    return await ScheduleService.get_master_timetable()


@router.post("/timetable/substitute")
async def request_substitution(
    data: SubstitutionRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Assign a substitute faculty for a specific date/slot"""
    from app.services.academic_assignment_service import AcademicAssignmentService

    result = await AcademicAssignmentService.request_substitution(
        data.slot_id, data.date, data.substitute_id, data.reason
    )
    if result:
        return result
    raise HTTPException(status_code=400, detail="Substitution failed.")


@router.post("/timetable/cancel")
async def cancel_class(
    data: CancellationRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Cancel a class session for a specific date/slot"""
    from app.services.academic_assignment_service import AcademicAssignmentService

    success = await AcademicAssignmentService.mark_class_cancelled(
        data.slot_id, data.date, data.reason
    )
    if success:
        return {"success": True, "message": "Class marked as cancelled and SmartBoard updated."}


@router.get("/infrastructure/smartboards")
async def list_smartboards(
    institution_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin", "infrastructure_admin"])),
):
    """List all registered hardware for an institution"""
    return await AdminService.list_smartboards(institution_id)


@router.post("/infrastructure/smartboards/{device_id}/status")
async def update_smartboard_status(
    device_id: str, data: SmartBoardStatusUpdate, current_user: Any = Depends(get_current_user)
):
    """Approve, Flag, or mark a SmartBoard for Maintenance"""
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    success = await AdminService.update_smartboard_status(
        device_id, data.status, current_user.id, data.reason
    )
    if success:
        return {"success": True, "message": f"SmartBoard status updated to {data.status}."}
    raise HTTPException(status_code=404, detail="SmartBoard not found.")


@router.post("/recovery/force-clear-device")
async def force_clear_device(
    data: ForceClearRequest, current_user: Any = Depends(get_current_user)
):
    """
    Senior Admin Action: Completely wipe a user's device binding.
    Use for lost phones or security overrides.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    success = await AdminService.force_clear_device(data.user_id, current_user.id, data.reason)
    if success:
        return {"success": True, "message": f"Device binding for {data.user_id} has been wiped."}
    raise HTTPException(status_code=404, detail="User not found.")


@router.get("/security/events")
async def list_security_events(
    limit: int = 50, unresolved_only: bool = False, current_user: Any = Depends(get_current_user)
):
    """Institutional Security Audit Log"""
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    return await AdminService.list_security_events(limit, unresolved_only)


@router.post("/recovery/revoke-user-session")
async def revoke_user_session(
    data: RevokeUserSessionRequest, current_user: Any = Depends(get_current_user)
):
    """
    Admin Action: Immediately revoke ALL active tokens for a specific user.

    If firebase_uid is null (user never logged in), this sets account_locked=True
    in Firestore so their first login attempt will be rejected.

    Unlike 'force-clear-device' (which wipes hardware binding), this endpoint
    ONLY kills the active session. The device binding remains intact so the
    user can log back in normally after the issue is resolved.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.audit_service import AuditService
    from app.services.token_blacklist_service import TokenBlacklistService

    if data.firebase_uid:
        # User has logged in before — kill active sessions via Redis
        await TokenBlacklistService.revoke_all_user_tokens(uid=data.firebase_uid)
        message = (
            f"All active tokens for user '{data.user_id}' have been revoked. "
            "They will receive a 401 on their next API call and must log in again."
        )
    else:
        # User has NEVER logged in — no sessions to revoke.
        # Set account_locked so their first login attempt is rejected.
        target_id = data.user_id.strip().lower()
        user_ref = db.collection("users").document(target_id)
        user_doc = await user_ref.get()

        if not user_doc.exists:
            raise HTTPException(status_code=404, detail=f"User '{data.user_id}' not found.")

        await user_ref.update(
            {
                "account_locked": True,
                "locked_at": SERVER_TIMESTAMP,
                "locked_reason": data.reason,
                "locked_by": current_user.id,
                "updated_at": SERVER_TIMESTAMP,
            }
        )
        message = (
            f"User '{data.user_id}' has never logged in (no active sessions). "
            f"Account locked to prevent first login. Reason: {data.reason}"
        )

    # Audit trail
    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="ADMIN_SESSION_REVOCATION",
        resource="AUTH",
        resource_id=data.user_id,
        details={
            "firebase_uid": data.firebase_uid,
            "reason": data.reason,
            "actor": current_user.id,
        },
    )

    return {"success": True, "message": message}


@router.post("/recovery/revoke-device")
async def revoke_device(
    data: RevokeDeviceRequest, current_user: Any = Depends(get_current_user)
):
    """
    Admin Action: Revoke a specific device for a user.

    Sets device_status to REVOKED in the user's device record and
    forces the student app to log out on its next Firestore listener sync.
    The student's other devices remain unaffected.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.audit_service import AuditService

    target_id = data.user_id.strip().lower()
    user_ref = db.collection("users").document(target_id)
    user_doc = await user_ref.get()

    if not user_doc.exists:
        raise HTTPException(status_code=404, detail=f"User '{data.user_id}' not found.")

    user_data = user_doc.to_dict()
    devices = user_data.get("devices", [])

    target_found = False
    for device in devices:
        if device.get("fingerprint") == data.device_fingerprint:
            device["device_status"] = "REVOKED"
            device["revoked_at"] = SERVER_TIMESTAMP
            device["revoked_by"] = current_user.id
            device["revoke_reason"] = data.reason
            target_found = True
            break

    if not target_found:
        raise HTTPException(
            status_code=404,
            detail=f"Device fingerprint '{data.device_fingerprint}' not found for user '{data.user_id}'.",
        )

    await user_ref.update({
        "devices": devices,
        "updated_at": SERVER_TIMESTAMP,
    })

    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="ADMIN_DEVICE_REVOCATION",
        resource="AUTH",
        resource_id=data.user_id,
        details={
            "device_fingerprint": data.device_fingerprint,
            "reason": data.reason,
            "actor": current_user.id,
        },
    )

    return {
        "success": True,
        "message": f"Device '{data.device_fingerprint}' revoked for user '{data.user_id}'.",
    }


@router.post("/recovery/reset-user-password")
async def reset_user_password(
    data: AdminPasswordResetRequest, current_user: Any = Depends(get_current_user)
):
    """
    Admin Action: Reset a user's password.

    If the user has been migrated to Firebase Auth (firebase_uid exists),
    the password is updated directly via Firebase Admin SDK — Firebase Auth
    becomes the single source of truth.

    If the user has NOT been migrated (firebase_uid is null), the PBKDF2
    hash is updated in Firestore as usual. The JIT migration will pick it
    up on the user's first login.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    from google.cloud.firestore import DELETE_FIELD

    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.core.security import get_password_hash
    from app.services.audit_service import AuditService

    target_id = data.user_id.strip().lower()
    user_ref = db.collection("users").document(target_id)
    user_doc = await user_ref.get()

    if not user_doc.exists:
        raise HTTPException(status_code=404, detail=f"User '{data.user_id}' not found.")

    user_data = user_doc.to_dict()
    firebase_uid = user_data.get("firebase_uid")

    if firebase_uid:
        # Firebase Auth is the source of truth — update there directly.
        try:
            from firebase_admin import auth as firebase_auth

            firebase_auth.update_user(firebase_uid, password=data.new_password)
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to update Firebase Auth password: {str(e)}",
            )

        # Remove legacy password_hash from Firestore (single source of truth)
        await user_ref.update(
            {
                "password_hash": DELETE_FIELD,
                "updated_at": SERVER_TIMESTAMP,
            }
        )
        message = f"Password for user '{data.user_id}' updated in Firebase Auth."
    else:
        # User not yet migrated — update Firestore hash. JIT migration will use it.
        hashed = get_password_hash(data.new_password)
        await user_ref.update(
            {
                "password_hash": hashed,
                "updated_at": SERVER_TIMESTAMP,
            }
        )
        message = (
            f"Password for user '{data.user_id}' updated in Firestore. "
            "Will be migrated to Firebase Auth on next login."
        )

    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="ADMIN_PASSWORD_RESET",
        resource="AUTH",
        resource_id=target_id,
        details={
            "firebase_uid": firebase_uid,
            "updated_via": "firebase_auth" if firebase_uid else "firestore_hash",
            "actor": current_user.id,
        },
    )

    return {"success": True, "message": message}


@router.post("/recovery/full-account-recovery")
async def full_account_recovery(
    data: AccountRecoveryRequest, current_user: Any = Depends(get_current_user)
):
    """
    COMPLETE ACCOUNT RECOVERY: One-shot reset for total lockout scenarios.

    Use this when a user has completely lost access — no password, no email
    access, no registered device. The admin verifies the user's identity
    out-of-band (in person), then fires this single endpoint.

    What it does atomically:
      1. Generates a cryptographically secure temporary password (16 chars)
      2. Updates Firebase Auth password (or Firestore hash if pre-migration)
      3. Clears device binding so user can register a new device
      4. Revokes all active sessions/tokens
      5. Sets account status to ACTIVE + permit_swap for immediate registration
      6. Sends a security alert email to the user's registered email
      7. Logs a full audit trail (action type: ADMIN_FULL_ACCOUNT_RECOVERY)

    Returns the temporary password — the admin gives it to the user in person.
    The user must change it on first login.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    success, temp_password = await AdminService.full_account_recovery(
        data.user_id, current_user.id, data.reason
    )

    if not success:
        raise HTTPException(status_code=404, detail=f"User '{data.user_id}' not found.")

    return {
        "success": True,
        "message": f"Account recovery completed for '{data.user_id}'.",
        "temporary_password": temp_password,
        "user_id": data.user_id,
        "requires_device_registration": True,
        "note": "Provide this temporary password to the user in person. User must register a new device and change password on first login.",
    }


@router.post("/recovery/unblock-user")
async def unblock_user(data: ForceClearRequest, current_user: Any = Depends(get_current_user)):
    """
    Admin Action: Lift a BLOCKED status from a user account.

    The automated Action Engine may suspend accounts on detection of HIGH/CRITICAL
    anomaly flags. This endpoint allows an admin to reinstate a user if the
    system produced a false positive.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.audit_service import AuditService

    target_id = data.user_id.strip().lower()
    user_ref = db.collection("users").document(target_id)
    user_doc = await user_ref.get()

    if not user_doc.exists:
        raise HTTPException(status_code=404, detail=f"User '{data.user_id}' not found.")

    await user_ref.update(
        {
            "status": "ACTIVE",
            "unblocked_at": SERVER_TIMESTAMP,
            "unblocked_by": current_user.id,
            "unblock_reason": data.reason,
            "updated_at": SERVER_TIMESTAMP,
        }
    )

    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="ADMIN_UNBLOCK_USER",
        resource="USER",
        resource_id=target_id,
        details={"reason": data.reason},
    )

    return {
        "success": True,
        "message": f"User '{data.user_id}' has been reinstated to ACTIVE status.",
    }


@router.post("/maintenance/sweep-expired-sessions")
async def sweep_expired_sessions(current_user: Any = Depends(get_current_user)):
    """
    Close zombie sessions and sweep ghost pre-allocations.

    Phase 1 — Zombie active sessions:
      Queries ActiveSessions with status="active" and closes any
      that have been running longer than MAX_DURATION_MINUTES (180).

    Phase 2 — Ghost pre-allocated sessions (Guardrail 3):
      Queries ActiveSessions with status="pre-allocated" and hard-deletes
      any that were created more than GHOST_TTL_MINUTES (45) ago.
      These are sessions where preflight fired but ignition never happened
      (e.g., faculty got sick, class canceled).

    Idempotent — safe to call from Cloud Scheduler every 10 minutes.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    MAX_DURATION_MINUTES = 180
    GHOST_TTL_MINUTES = 45
    from datetime import UTC, datetime, timedelta

    from app.core.firebase import db
    from app.services.active_sessions_service import ActiveSessionsService
    from app.services.audit_service import AuditService

    # ── Phase 1: Zombie active sessions ──────────────────────────────────
    cutoff = datetime.now(UTC) - timedelta(minutes=MAX_DURATION_MINUTES)
    closed = 0
    errors = 0

    query = db.collection("sessions").where(filter=FieldFilter("status", "==", "active"))
    async for doc in query.stream():
        data = doc.to_dict()
        ignited = data.get("ignited_at")
        if not ignited:
            continue
        if isinstance(ignited, datetime):
            ignited_ts = ignited
        else:
            continue

        if ignited_ts < cutoff:
            session_id = doc.id
            try:
                await ActiveSessionsService.end_active_session(session_id)
                await AuditService.log_action(
                    actor_id="system",
                    action_type="SYSTEM_SWEEP_EXPIRED",
                    resource="SESSION",
                    resource_id=session_id,
                    details={
                        "reason": "Session exceeded max duration",
                        "ignited_at": ignited_ts.isoformat(),
                        "duration_minutes": (datetime.now(UTC) - ignited_ts).total_seconds() // 60,
                    },
                )
                closed += 1
            except Exception as e:
                logger.error("Sweep failed for session %s: %s", session_id, e)
                errors += 1

    # ── Phase 2: Ghost pre-allocated sessions (Guardrail 3) ──────────────
    ghost_cutoff = datetime.now(UTC) - timedelta(minutes=GHOST_TTL_MINUTES)
    ghosts_purged = 0
    ghost_errors = 0

    ghost_query = db.collection("sessions").where(filter=FieldFilter("status", "==", SessionStatus.PRE_ALLOCATED))
    async for doc in ghost_query.stream():
        data = doc.to_dict()
        preflighted = data.get("preflighted_at")
        if not preflighted:
            continue
        if isinstance(preflighted, datetime):
            preflight_ts = preflighted
        else:
            continue

        if preflight_ts < ghost_cutoff:
            session_id = doc.id
            try:
                from app.services.active_sessions_service import ActiveSessionsService
                await ActiveSessionsService.end_active_session(session_id, completion_status="expired")
                logger.info("Ghost purged: pre-allocated session %s (age > %d min)", session_id, GHOST_TTL_MINUTES)
                await AuditService.log_action(
                    actor_id="system",
                    action_type="SYSTEM_SWEEP_GHOST",
                    resource="SESSION",
                    resource_id=session_id,
                    details={
                        "reason": "Pre-allocated session expired without ignition",
                        "preflighted_at": preflight_ts.isoformat(),
                        "age_minutes": (datetime.now(UTC) - preflight_ts).total_seconds() // 60,
                    },
                )
                ghosts_purged += 1
            except Exception as e:
                logger.error("Ghost sweep failed for %s: %s", session_id, e)
                ghost_errors += 1

    total_closed = closed + ghosts_purged
    total_errors = errors + ghost_errors
    return {
        "success": True,
        "sessions_closed": closed,
        "ghosts_purged": ghosts_purged,
        "errors": total_errors,
        "message": f"Closed {closed} zombie sessions, purged {ghosts_purged} ghosts ({total_errors} errors).",
    }


# ═══════════════════════════════════════════════════════════════════
# QR Key Rotation (Admin)
# ═══════════════════════════════════════════════════════════════════


@router.get("/qr-keys/status")
async def get_qr_key_status(current_user: UserProfile = Depends(get_current_user)):
    """View QR signing key status (without exposing key values)."""
    if current_user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return await KeyManagerService.get_key_status()


@router.post("/qr-keys/rotate")
async def rotate_qr_key(current_user: UserProfile = Depends(get_current_user)):
    """Generate a new QR signing key. Previous key enters grace period."""
    if current_user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Admin privileges required")
    config = await KeyManagerService.rotate_key()
    return {
        "success": True,
        "active_version": config.get("active_version"),
        "rotated_at": config.get("rotated_at"),
        "message": f"Key rotated. New active version: {config.get('active_version')}",
    }


@router.post("/sessions/sweep")
async def manual_session_sweep(current_user: UserProfile = Depends(get_current_user)):
    """Manually trigger the session lifecycle sweeper."""
    if current_user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Admin privileges required")
    from app.services.session_sweeper import SessionSweeper
    return await SessionSweeper.sweep_once_now()
