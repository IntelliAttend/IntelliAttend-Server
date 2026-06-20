"""
Admin API - Institutional Onboarding and Management
"""

import json
from typing import Any

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.redis import redis_client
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
from app.services.admin.board_admin_service import BoardAdminService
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


@router.post("/boards")
async def create_board(
    data: dict,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Create a SmartBoard user in PostgreSQL with BoardProfile and room assignment."""
    board_id = data.get("board_id")
    if not board_id:
        raise HTTPException(status_code=400, detail="board_id is required")
    try:
        result = await BoardAdminService.create_board(
            board_id=board_id,
            name=data.get("name", board_id),
            email=data.get("email", f"{board_id}@smartboard.intelliattend.com"),
            room_id=data.get("room_id"),
            firebase_uid=data.get("firebase_uid"),
            device_name=data.get("device_name"),
            institution_id=data.get("institution_id"),
        )
        return {"success": True, "board": result}
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        logger.error("Failed to create board %s: %s", board_id, str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to create board.")


@router.get("/boards")
async def list_boards(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """List all SmartBoard users with their room assignments."""
    return await BoardAdminService.list_boards()


@router.get("/boards/{board_id}")
async def get_board(
    board_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Get details for a single SmartBoard."""
    result = await BoardAdminService.get_board(board_id)
    if not result:
        raise HTTPException(status_code=404, detail="Board not found")
    return result


@router.put("/boards/{board_id}")
async def update_board(
    board_id: str,
    data: dict,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Update a SmartBoard's name, email, room assignment, or active status."""
    result = await BoardAdminService.update_board(
        board_id=board_id,
        name=data.get("name"),
        email=data.get("email"),
        room_id=data.get("room_id"),
        device_name=data.get("device_name"),
        is_active=data.get("is_active"),
    )
    if not result:
        raise HTTPException(status_code=404, detail="Board not found")
    return {"success": True, "board": result}


@router.delete("/boards/{board_id}")
async def delete_board(
    board_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Soft-delete a SmartBoard user and deactivate it."""
    success = await BoardAdminService.delete_board(board_id)
    if not success:
        raise HTTPException(status_code=404, detail="Board not found")
    return {"success": True, "message": f"Board {board_id} deactivated."}


@router.post("/boards/{board_id}/assign-room")
async def assign_board_room(
    board_id: str,
    data: dict,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Assign or reassign a SmartBoard to a room. Warms hydration cache."""
    room_id = data.get("room_id")
    if not room_id:
        raise HTTPException(status_code=400, detail="room_id is required")
    try:
        result = await BoardAdminService.assign_room(board_id, room_id)
        if not result:
            raise HTTPException(status_code=404, detail="Board not found")
        return {"success": True, "board": result}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Failed to assign room for board %s: %s", board_id, str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to assign room.")


@router.get("/boards/{board_id}/drift")
async def get_board_drift_history(
    board_id: str,
    limit: int = 50,
    offset: int = 0,
    drift_detected_only: bool = False,
    from_date: str | None = None,
    to_date: str | None = None,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Clock drift history for a SmartBoard from PostgreSQL.

    Positive drift = board clock is AHEAD of server (board_timestamp > server_time).
    Negative drift = board clock is BEHIND server.

    Filters:
      - limit (default 50, max 200)
      - offset (for pagination)
      - drift_detected_only=true → only readings where |drift_ms| > 3000ms
      - from_date / to_date (ISO-8601, e.g. 2026-06-01 or 2026-06-19T10:00:00)
    """
    from app.core.database import get_session_factory
    from app.models.board_drift_log import BoardDriftLog
    from sqlalchemy import select, desc, and_
    from datetime import datetime, timezone

    limit = min(limit, 200)
    factory = get_session_factory()
    try:
        async with factory() as session:
            conditions = [BoardDriftLog.board_id == board_id]
            if drift_detected_only:
                conditions.append(BoardDriftLog.drift_detected == True)
            if from_date:
                try:
                    conditions.append(BoardDriftLog.recorded_at >= datetime.fromisoformat(from_date))
                except ValueError:
                    pass
            if to_date:
                try:
                    conditions.append(BoardDriftLog.recorded_at <= datetime.fromisoformat(to_date))
                except ValueError:
                    pass

            count_q = select(BoardDriftLog.id).where(and_(*conditions))
            total = (await session.execute(count_q)).scalar()

            q = (
                select(BoardDriftLog)
                .where(and_(*conditions))
                .order_by(desc(BoardDriftLog.recorded_at))
                .offset(offset)
                .limit(limit)
            )
            rows = (await session.execute(q)).scalars().all()

        history = [
            {
                "id": r.id,
                "board_id": r.board_id,
                "room_id": r.room_id,
                "server_received_at_ms": r.server_received_at_ms,
                "board_timestamp_ms": r.board_timestamp_ms,
                "drift_ms": r.drift_ms,
                "uptime_seconds": r.uptime_seconds,
                "app_version": r.app_version,
                "screen_state": r.screen_state,
                "drift_detected": r.drift_detected,
                "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
            }
            for r in rows
        ]

        return {
            "board_id": board_id,
            "total_readings": total,
            "returned_count": len(history),
            "offset": offset,
            "limit": limit,
            "filters": {
                "drift_detected_only": drift_detected_only,
                "from_date": from_date,
                "to_date": to_date,
            },
            "drift_history": history,
            "latest_drift_ms": history[0]["drift_ms"] if history else None,
        }
    except Exception as e:
        logger.error("Failed to fetch drift history for board %s: %s", board_id, str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to fetch drift history.")


@router.get("/boards/drift/summary")
async def get_all_boards_drift_summary(
    drift_detected_only: bool = False,
    limit: int = 50,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Latest drift reading per SmartBoard across the fleet.

    Use drift_detected_only=true to surface only boards with clocks out of sync.
    Returns one row per board ordered by most recent heartbeat.
    """
    from app.core.database import get_session_factory
    from app.models.board_drift_log import BoardDriftLog
    from sqlalchemy import select, desc, distinct, and_

    factory = get_session_factory()
    try:
        async with factory() as session:
            subq = (
                select(
                    BoardDriftLog.board_id,
                    BoardDriftLog.recorded_at,
                )
                .order_by(BoardDriftLog.board_id, desc(BoardDriftLog.recorded_at))
                .distinct(BoardDriftLog.board_id)
            ).subquery()

            q = (
                select(BoardDriftLog)
                .join(subq, and_(
                    BoardDriftLog.board_id == subq.c.board_id,
                    BoardDriftLog.recorded_at == subq.c.recorded_at,
                ))
                .order_by(desc(BoardDriftLog.recorded_at))
                .limit(limit)
            )
            if drift_detected_only:
                q = q.where(BoardDriftLog.drift_detected == True)

            rows = (await session.execute(q)).scalars().all()

        boards = [
            {
                "board_id": r.board_id,
                "room_id": r.room_id,
                "drift_ms": r.drift_ms,
                "drift_detected": r.drift_detected,
                "app_version": r.app_version,
                "uptime_seconds": r.uptime_seconds,
                "screen_state": r.screen_state,
                "last_heartbeat": r.recorded_at.isoformat() if r.recorded_at else None,
            }
            for r in rows
        ]

        return {
            "boards": boards,
            "total": len(boards),
            "filters": {"drift_detected_only": drift_detected_only},
        }
    except Exception as e:
        logger.error("Failed to fetch drift summary: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to fetch drift summary.")


@router.get("/boards/status")
async def get_all_boards_live_status(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Fleet-wide live status for all SmartBoards.
    Merges PostgreSQL profile + heartbeat data with Redis live data.
    Returns online/offline per board, last seen, session, telemetry, drift.
    """
    from app.services.admin.board_admin_service import BoardAdminService

    boards_raw = await BoardAdminService.list_boards()
    now_utc = datetime.now(UTC)

    enriched = []
    online_count = 0
    offline_count = 0
    drift_warnings = 0
    for b in boards_raw:
        bid = b["board_id"]

        last_hb = b.get("last_heartbeat_at")
        is_online = False
        if last_hb:
            try:
                age = now_utc - datetime.fromisoformat(last_hb.replace("Z", "+00:00"))
                is_online = age.total_seconds() < 2100
            except Exception:
                pass

        clock_drift_ms = None
        wifi_signal = None
        storage = None
        current_session_id = None
        current_session_status = None

        if redis_client:
            try:
                raw = await redis_client.get(f"board:heartbeat:{bid}")
                if raw:
                    data = json.loads(raw)
                    clock_drift_ms = data.get("clock_drift_ms")
            except Exception:
                pass
            try:
                tel = await redis_client.hgetall(f"board:telemetry:{bid}")
                if tel:
                    wifi_raw = tel.get("wifi_signal_dbm")
                    wifi_signal = int(wifi_raw) if wifi_raw else None
                    storage_raw = tel.get("available_storage_gb")
                    storage = float(storage_raw) if storage_raw else None
            except Exception:
                pass
            try:
                sess_raw = await redis_client.get(f"board:session:{bid}")
                if sess_raw:
                    sess = json.loads(sess_raw)
                    current_session_id = sess.get("session_id")
                    current_session_status = sess.get("status")
            except Exception:
                pass

        drift_warn = clock_drift_ms is not None and abs(clock_drift_ms) > 3000

        enriched.append({
            "board_id": bid,
            "name": b.get("name"),
            "room_id": b.get("room_id"),
            "room_number": b.get("room_number"),
            "building": b.get("building"),
            "auth_status": b.get("auth_status"),
            "is_active": b.get("is_active"),
            "device_name": b.get("device_name"),
            "institution_name": b.get("institution_name"),
            "last_heartbeat_at": last_hb,
            "is_online": is_online,
            "app_version": b.get("app_version"),
            "screen_state": b.get("screen_state"),
            "clock_drift_ms": clock_drift_ms,
            "is_drift_warning": drift_warn,
            "wifi_signal_dbm": wifi_signal,
            "available_storage_gb": storage,
            "current_session_id": current_session_id,
            "current_session_status": current_session_status,
        })
        if is_online:
            online_count += 1
        else:
            offline_count += 1
        if drift_warn:
            drift_warnings += 1

    return {
        "boards": enriched,
        "total": len(enriched),
        "online": online_count,
        "offline": offline_count,
        "drift_warnings": drift_warnings,
    }


@router.get("/boards/{board_id}/status")
async def get_board_live_status(
    board_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Single SmartBoard live status — merges PostgreSQL profile with Redis live data.
    """
    from app.services.admin.board_admin_service import BoardAdminService

    board = await BoardAdminService.get_board(board_id)
    if not board:
        raise HTTPException(status_code=404, detail="Board not found")

    now_utc = datetime.now(UTC)
    last_hb = board.get("last_heartbeat_at")
    is_online = False
    if last_hb:
        try:
            age = now_utc - datetime.fromisoformat(last_hb.replace("Z", "+00:00"))
            is_online = age.total_seconds() < 2100
        except Exception:
            pass

    clock_drift_ms = None
    wifi_signal = None
    storage = None
    current_session_id = None
    current_session_status = None
    server_timestamp_ms = None

    if redis_client:
        try:
            raw = await redis_client.get(f"board:heartbeat:{board_id}")
            if raw:
                data = json.loads(raw)
                clock_drift_ms = data.get("clock_drift_ms")
        except Exception:
            pass
        try:
            tel = await redis_client.hgetall(f"board:telemetry:{board_id}")
            if tel:
                wifi_raw = tel.get("wifi_signal_dbm")
                wifi_signal = int(wifi_raw) if wifi_raw else None
                storage_raw = tel.get("available_storage_gb")
                storage = float(storage_raw) if storage_raw else None
        except Exception:
            pass
        try:
            sess_raw = await redis_client.get(f"board:session:{board_id}")
            if sess_raw:
                sess = json.loads(sess_raw)
                current_session_id = sess.get("session_id")
                current_session_status = sess.get("status")
        except Exception:
            pass

    drift_warn = clock_drift_ms is not None and abs(clock_drift_ms) > 3000

    board["last_heartbeat_at"] = last_hb
    board["is_online"] = is_online
    board["clock_drift_ms"] = clock_drift_ms
    board["is_drift_warning"] = drift_warn
    board["wifi_signal_dbm"] = wifi_signal
    board["available_storage_gb"] = storage
    board["current_session_id"] = current_session_id
    board["current_session_status"] = current_session_status

    return board


@router.get("/heartbeats")
async def get_all_heartbeats(
    limit: int = 50,
    offset: int = 0,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    List all board heartbeats from the append-only board_heartbeats table.
    Returns latest heartbeat per board, with stale status (30 min threshold).
    """
    from app.core.database import get_session_factory
    from app.models.board_heartbeat import BoardHeartbeat
    from app.models.user import User
    from sqlalchemy import select, desc, func

    limit = min(limit, 200)
    factory = get_session_factory()
    try:
        async with factory() as session:
            latest_per_board = (
                select(
                    BoardHeartbeat.board_id,
                    func.max(BoardHeartbeat.last_heartbeat_at).label("last_heartbeat_at"),
                )
                .group_by(BoardHeartbeat.board_id)
                .order_by(desc("last_heartbeat_at"))
                .subquery()
            )

            q = (
                select(BoardHeartbeat, User)
                .join(User, BoardHeartbeat.board_id == User.id)
                .join(
                    latest_per_board,
                    (BoardHeartbeat.board_id == latest_per_board.c.board_id)
                    & (BoardHeartbeat.last_heartbeat_at == latest_per_board.c.last_heartbeat_at),
                )
                .order_by(desc(BoardHeartbeat.last_heartbeat_at))
                .offset(offset)
                .limit(limit)
            )
            rows = (await session.execute(q)).all()

        now_utc = datetime.now(UTC)
        result = []
        for hb, user in rows:
            age_seconds = (now_utc - hb.last_heartbeat_at).total_seconds()
            result.append({
                "board_id": hb.board_id,
                "board_name": user.name or user.id,
                "email": user.email,
                "last_heartbeat_at": hb.last_heartbeat_at.isoformat() if hb.last_heartbeat_at else None,
                "screen_state": hb.screen_state,
                "app_version": hb.app_version,
                "uptime_seconds": hb.uptime_seconds,
                "stale": age_seconds > 2100,
            })

        return {
            "heartbeats": result,
            "total": len(result),
            "offset": offset,
            "limit": limit,
        }
    except Exception as e:
        logger.error("Failed to fetch heartbeats: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to fetch heartbeats.")


@router.get("/heartbeats/stale")
async def get_stale_heartbeats(
    limit: int = 50,
    offset: int = 0,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    List boards that are stale (no heartbeat in > 30 min).
    """
    from app.core.database import get_session_factory
    from app.models.board_heartbeat import BoardHeartbeat
    from app.models.user import User
    from sqlalchemy import select, desc, func

    limit = min(limit, 200)
    factory = get_session_factory()
    try:
        async with factory() as session:
            latest_per_board = (
                select(
                    BoardHeartbeat.board_id,
                    func.max(BoardHeartbeat.last_heartbeat_at).label("last_heartbeat_at"),
                )
                .group_by(BoardHeartbeat.board_id)
                .subquery()
            )

            q = (
                select(BoardHeartbeat, User)
                .join(User, BoardHeartbeat.board_id == User.id)
                .join(
                    latest_per_board,
                    (BoardHeartbeat.board_id == latest_per_board.c.board_id)
                    & (BoardHeartbeat.last_heartbeat_at == latest_per_board.c.last_heartbeat_at),
                )
                .order_by(desc(BoardHeartbeat.last_heartbeat_at))
                .offset(offset)
                .limit(limit)
            )
            rows = (await session.execute(q)).all()

        now_utc = datetime.now(UTC)
        now_30m_ago = datetime.now(UTC).timestamp() - 1800
        result = []
        for hb, user in rows:
            age_seconds = (now_utc - hb.last_heartbeat_at).total_seconds()
            if age_seconds <= 2100:
                continue
            result.append({
                "board_id": hb.board_id,
                "board_name": user.name or user.id,
                "email": user.email,
                "last_heartbeat_at": hb.last_heartbeat_at.isoformat() if hb.last_heartbeat_at else None,
                "screen_state": hb.screen_state,
                "app_version": hb.app_version,
                "uptime_seconds": hb.uptime_seconds,
                "stale_seconds": int(age_seconds),
            })

        return {
            "stale_boards": result,
            "total": len(result),
            "offset": offset,
            "limit": limit,
        }
    except Exception as e:
        logger.error("Failed to fetch stale heartbeats: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to fetch stale heartbeats.")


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
