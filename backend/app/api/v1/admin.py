"""
Admin API - Institutional Onboarding and Management
"""

from typing import Any

import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.security import get_current_user, role_checker
from app.schemas.auth_schema import UserProfile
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
from app.schemas.security_schema import (
    AccountRecoveryRequest,
    AdminPasswordResetRequest,
    ForceClearRequest,
    RevokeDeviceRequest,
    RevokeUserSessionRequest,
)
from app.services.admin_service import AdminService
from app.services.auth_service import AuthService  # For role checking if needed
from app.services.security.key_manager_service import KeyManagerService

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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("onboard_institution failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


@router.get("/snapshot", response_model=DatabaseSnapshot)
async def get_database_snapshot(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Get a complete overview of all hierarchical data"""
    try:
        return await AdminService.get_snapshot()
    except Exception as e:
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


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
    from app.services.common.cache_invalidator import invalidate_section_course

    success = await AcademicAssignmentService.assign_faculty_to_subject(
        data.faculty_id, data.subject_id, data.section_id, data.is_primary
    )
    if success:
        import asyncio
        asyncio.create_task(invalidate_section_course(data.section_id, data.subject_id))
        return {"success": True, "message": "Faculty assigned successfully."}
    raise HTTPException(status_code=400, detail="Assignment failed. Verify IDs.")


@router.post("/timetable/slot")
async def create_timetable_slot(
    data: dict,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Create a validated timetable slot with conflict detection."""
    try:
        slot_id = await AdminService.create_timetable_slot(data)
        
        import asyncio
        from app.services.common.cache_invalidator import invalidate_timetable_slot
        
        asyncio.create_task(invalidate_timetable_slot(int(slot_id)))
        
        return {"success": True, "slot_id": slot_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=e.args[0] if e.args else "Validation error.")
    except Exception as e:
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


@router.get("/timetable/slots")
async def list_timetable_slots(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin", "infrastructure_admin"])),
):
    """List all timetable slots from PostgreSQL."""
    return await AdminService.get_master_timetable()


@router.get("/slot-definitions")
async def get_slot_definitions(
    institution_id: str = "default",
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin", "infrastructure_admin"])),
):
    """Get the institution's time grid slot definitions"""
    try:
        from app.services.academic.slot_definition_service import SlotDefinitionService
        
        definitions = await SlotDefinitionService.get_definitions(institution_id)
        if definitions is None:
            return {"institution_id": institution_id, "slots": []}
        return definitions
    except Exception as e:
        logger.error("Admin endpoint error: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="An internal error occurred.")


@router.put("/slot-definitions")
async def update_slot_definitions(
    data: dict,
    institution_id: str = "default",
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Update the institution's slot definition time grid and propagate changes."""
    from app.services.academic.slot_definition_service import SlotDefinitionService

    try:
        new_slots = data.get("slots", [])
        changed_slots = await SlotDefinitionService.save_definitions(
            institution_id=institution_id, new_slots=new_slots
        )

        import asyncio
        from app.services.common.cache_invalidator import invalidate_all_hydration

        asyncio.create_task(invalidate_all_hydration())

        logger.info(
            "Slot definitions updated for %s (%d slots, %d changed times) by %s",
            institution_id, len(new_slots), len(changed_slots), current_user.id,
        )

        return {
            "success": True,
            "slots": len(new_slots),
            "updated_timetable_rows": len(changed_slots),
            "message": f"Slot definitions updated. {len(changed_slots)} timetable slots adjusted.",
        }
    except Exception as e:
        logger.error("Failed to update slot definitions: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to update slot definitions.")


@router.put("/timetable/slot/{slot_id}")
async def update_timetable_slot(
    slot_id: str,
    data: dict,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Update a timetable slot."""
    try:
        await AdminService.update_timetable_slot(slot_id, data)

        import asyncio
        from app.services.common.cache_invalidator import invalidate_timetable_slot

        asyncio.create_task(invalidate_timetable_slot(int(slot_id)))

        return {"success": True, "message": "Timetable slot updated."}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=e.args[0] if e.args else "Slot not found.")
    except Exception as e:
        logger.error("Failed to update timetable slot %s: %s", slot_id, str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to update timetable slot.")


@router.delete("/timetable/slot/{slot_id}")
async def delete_timetable_slot(
    slot_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Delete a timetable slot."""
    try:
        await AdminService.delete_timetable_slot(slot_id)

        import asyncio
        from app.services.common.cache_invalidator import invalidate_timetable_slot

        asyncio.create_task(invalidate_timetable_slot(int(slot_id)))

        return {"success": True, "message": "Timetable slot deleted."}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=e.args[0] if e.args else "Slot not found.")
    except Exception as e:
        logger.error("Failed to delete timetable slot %s: %s", slot_id, str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to delete timetable slot.")


@router.get("/timetable/master")
async def get_master_timetable(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Get the full institutional weekly schedule from PostgreSQL"""
    return await AdminService.get_master_timetable()


@router.post("/timetable/substitute")
async def request_substitution(
    data: SubstitutionRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Assign a substitute faculty for a specific date/slot"""
    from app.services.academic_assignment_service import AcademicAssignmentService
    from app.services.common.cache_invalidator import invalidate_timetable_slot

    result = await AcademicAssignmentService.request_substitution(
        data.slot_id, data.date, data.substitute_id, data.reason
    )
    if result:
        import asyncio
        asyncio.create_task(invalidate_timetable_slot(data.slot_id))
        return result
    raise HTTPException(status_code=400, detail="Substitution failed.")


@router.post("/timetable/cancel")
async def cancel_class(
    data: CancellationRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Cancel a class session for a specific date/slot"""
    from app.services.academic_assignment_service import AcademicAssignmentService
    from app.services.common.cache_invalidator import invalidate_timetable_slot

    success = await AcademicAssignmentService.mark_class_cancelled(
        data.slot_id, data.date, data.reason
    )
    if success:
        import asyncio
        asyncio.create_task(invalidate_timetable_slot(data.slot_id))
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

    Unlike 'force-clear-device' (which wipes hardware binding), this endpoint
    ONLY kills the active session. The device binding remains intact so the
    user can log back in normally after the issue is resolved.

    Use cases:
    - Admin sees suspicious login and wants to force re-authentication.
    - Security incident where tokens may have been compromised.
    - Complement to the automated Action Engine for manual override.
    """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    from app.services.audit_service import AuditService
    from app.services.token_blacklist_service import TokenBlacklistService

    # Set the Redis kill switch for this Firebase UID
    await TokenBlacklistService.revoke_all_user_tokens(uid=data.firebase_uid)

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

    return {
        "success": True,
        "message": (
            f"All active tokens for user '{data.user_id}' have been revoked. "
            "They will receive a 401 on their next API call and must log in again."
        ),
    }


@router.post("/recovery/unblock-user")
async def unblock_user(data: ForceClearRequest, current_user: Any = Depends(get_current_user)):
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.post("/recovery/revoke-device")
async def revoke_device(
    data: RevokeDeviceRequest, current_user: Any = Depends(get_current_user)
):
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.post("/recovery/reset-user-password")
async def reset_user_password(
    data: AdminPasswordResetRequest, current_user: Any = Depends(get_current_user)
):
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    target_id = data.user_id.strip().lower()

    # Firebase Auth is the source of truth — update there directly.
    try:
        from firebase_admin import auth as firebase_auth

        firebase_auth.update_user(target_id, password=data.new_password)
    except Exception as e:
        logger.error("Firebase password reset failed for user %s: %s", target_id, str(e)[:200])
        raise HTTPException(
            status_code=500,
            detail="Failed to update password. Firebase service may be unavailable.",
        )

    logger.info("Password reset for user %s by admin %s (via Firebase Auth)", data.user_id, current_user.id)

    return {"success": True, "message": f"Password for user '{data.user_id}' updated in Firebase Auth."}


@router.post("/recovery/full-account-recovery")
async def full_account_recovery(
    data: AccountRecoveryRequest, current_user: Any = Depends(get_current_user)
):
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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


@router.post("/bulk-import")
async def bulk_import(
    request: Request,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Upload a CSV file to bulk import students, enrollments, or timetable slots."""
    from app.core.database import get_session_factory
    from app.models.user import User
    from app.models.student_profile import StudentProfile
    from app.models.enrollment import Enrollment, TimetableSlot
    from app.models.department import Section, Course, Room
    from sqlalchemy import select
    from datetime import time
    import csv, io

    try:
        form = await request.form()
        file = form.get("file")
        import_type = form.get("type", "students")

        if not file or not file.filename:
            raise HTTPException(status_code=400, detail="No file provided")

        content = await file.read()
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))

        factory = get_session_factory()
        results = {"created": 0, "skipped": 0, "errors": []}

        async with factory() as session:
            if import_type == "students":
                for row in reader:
                    email = row.get("email", "").strip().lower()
                    name = row.get("name", "").strip()
                    roll = row.get("roll_number", row.get("roll", "")).strip().upper()
                    section_id = row.get("section_id", "").strip()

                    if not email or not name:
                        results["errors"].append(f"Missing email or name in row")
                        continue

                    existing = await session.get(User, email)
                    if existing:
                        results["skipped"] += 1
                        continue

                    user = User(id=email, email=email, name=name, role="student",
                                auth_status="pending", is_active=True)
                    session.add(user)

                    if roll:
                        sp = StudentProfile(user_id=email, roll_number=roll,
                                            section_id=section_id or None)
                        session.add(sp)
                    results["created"] += 1

            elif import_type == "enrollments":
                for row in reader:
                    student_email = row.get("student_email", "").strip().lower()
                    course_code = row.get("course_code", "").strip()
                    section_id = row.get("section_id", "").strip()
                    year = row.get("academic_year", "2025-2026")
                    sem = row.get("semester", "Fall")

                    if not student_email or not course_code:
                        results["errors"].append(f"Missing student_email or course_code")
                        continue

                    existing = await session.execute(
                        select(Enrollment).where(
                            Enrollment.student_id == student_email,
                            Enrollment.course_code == course_code,
                            Enrollment.section_id == section_id,
                        )
                    )
                    if existing.scalar_one_or_none():
                        results["skipped"] += 1
                        continue

                    enrollment = Enrollment(
                        student_id=student_email,
                        course_code=course_code,
                        section_id=section_id,
                        academic_year=year,
                        semester=sem,
                    )
                    session.add(enrollment)
                    results["created"] += 1

            elif import_type == "timetable":
                day_map = {"monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4, "friday": 5, "saturday": 6, "sunday": 7}
                for row in reader:
                    course_code = row.get("course_code", "").strip()
                    faculty_id = row.get("faculty_id", row.get("faculty_email", "")).strip().lower()
                    section_id = row.get("section_id", "").strip()
                    day_str = row.get("day", row.get("day_of_week", "")).strip().lower()
                    start_str = row.get("start_time", "09:00").strip()
                    end_str = row.get("end_time", "10:00").strip()
                    room_id = row.get("room_id", "").strip()

                    day = day_map.get(day_str, 1)
                    sh, sm = map(int, start_str.split(":"))
                    eh, em = map(int, end_str.split(":"))

                    slot = TimetableSlot(
                        course_code=course_code,
                        faculty_id=faculty_id,
                        section_id=section_id,
                        day_of_week=day,
                        start_time=time(sh, sm),
                        end_time=time(eh, em),
                        room_id=room_id or None,
                    )
                    session.add(slot)
                    results["created"] += 1

            await session.commit()

        logger.info("Bulk import (%s): %d created, %d skipped from %s",
                     import_type, results["created"], results["skipped"], file.filename)
        return {"success": True, "type": import_type, **results}

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Bulk import failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail=f"Import failed: {str(e)[:100]}")
