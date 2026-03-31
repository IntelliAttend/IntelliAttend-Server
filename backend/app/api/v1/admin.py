"""
Admin API - Institutional Onboarding and Management
"""


from typing import Any
from fastapi import APIRouter, Depends, HTTPException

from app.schemas.admin_schema import (
    AcademicAssignmentRequest,
    BlockCreate,
    DatabaseSnapshot,
    DepartmentCreate,
    DepartmentResponse,
    DeviceSwapRequest,
    FacultyOnboarding,
    InstitutionOnboarding,
    RoomOnboarding,
    SectionCreate,
    StudentOnboarding,
    SubjectCreate,
    SubstitutionRequest,
    CancellationRequest,
    SmartBoardStatusUpdate,
)
from app.schemas.security_schema import ForceClearRequest


from app.services.admin_service import AdminService
from app.services.auth_service import AuthService # For role checking if needed
from app.core.security import get_current_user

router = APIRouter()


@router.post("/institutions", response_model=dict[str, str])
async def onboard_institution(data: InstitutionOnboarding):
    """ Register a new institution (creates a campus) """
    try:
        inst_id = await AdminService.onboard_institution(data)
        return {"success": "True", "institution_id": inst_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/departments", response_model=dict[str, str])
async def create_department(dept: DepartmentCreate):
    """ Register a new department """
    try:
        dept_id = await AdminService.create_department(dept)
        return {"success": "True", "department_id": dept_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/departments", response_model=list[DepartmentResponse])
async def list_departments(institution_id: str | None = None):
    """ List all departments """
    departments = await AdminService.list_departments(institution_id)
    return departments


@router.post("/students", response_model=dict[str, str])
async def onboard_student(data: StudentOnboarding):
    """ Onboard a student and create auth record """
    try:
        roll_number = await AdminService.onboard_student(data)
        return {"success": "True", "roll_number": roll_number}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/faculty", response_model=dict[str, str])
async def onboard_faculty(data: FacultyOnboarding):
    """ Onboard a faculty member """
    try:
        faculty_email = await AdminService.onboard_faculty(data)
        return {"success": "True", "faculty_email": faculty_email}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/infrastructure/rooms", response_model=dict[str, str])
async def register_room(data: RoomOnboarding):
    """ Register a room with full infrastructure (WiFi/BLE) """
    try:
        room_id = await AdminService.register_room_complete(data)
        return {"success": "True", "room_id": room_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/infrastructure/blocks", response_model=dict[str, str])
async def create_block(data: BlockCreate):
    """ Register a physical block """
    try:
        block_id = await AdminService.create_block(data)
        return {"success": "True", "block_id": block_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/academic/sections", response_model=dict[str, str])
async def create_section(data: SectionCreate):
    """ Register an academic section """
    try:
        section_id = await AdminService.create_section(data)
        return {"success": "True", "section_id": section_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/academic/subjects", response_model=dict[str, str])
async def create_subject(data: SubjectCreate):
    """ Register an academic subject/course """
    try:
        subject_id = await AdminService.create_subject(data)
        return {"success": "True", "subject_id": subject_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/snapshot", response_model=DatabaseSnapshot)
async def get_database_snapshot():
    """ Get a complete overview of all hierarchical data """
    try:
        return await AdminService.get_snapshot()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/recovery/permit-device-swap")
async def permit_device_swap(
    data: DeviceSwapRequest,
    current_user: Any = Depends(get_current_user)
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
        return {"success": True, "message": f"Device swap permitted for {data.identifier}. They can now register a new device."}
    
    raise HTTPException(status_code=404, detail="User not found.")


@router.post("/academic/assign-faculty")
async def assign_faculty(data: AcademicAssignmentRequest):
    """ Bind a faculty member to a specific subject and section """
    from app.services.academic_assignment_service import AcademicAssignmentService
    success = await AcademicAssignmentService.assign_faculty_to_subject(
        data.faculty_id, data.subject_id, data.section_id, data.is_primary
    )
    if success:
        return {"success": True, "message": "Faculty assigned successfully."}
    raise HTTPException(status_code=400, detail="Assignment failed. Verify IDs.")


@router.post("/timetable/slot")
async def create_timetable_slot(data: dict):
    """ Create a validated timetable slot with conflict detection """
    try:
        slot_id = await AdminService.create_timetable_slot(data)
        return {"success": True, "slot_id": slot_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/timetable/master")
async def get_master_timetable():
    """ Get the full institutional weekly schedule """
    from app.services.schedule_service import ScheduleService
    return await ScheduleService.get_master_timetable()


@router.post("/timetable/substitute")
async def request_substitution(data: SubstitutionRequest):
    """ Assign a substitute faculty for a specific date/slot """
    from app.services.academic_assignment_service import AcademicAssignmentService
    success = await AcademicAssignmentService.request_substitution(
        data.slot_id, data.date, data.substitute_id, data.reason
    )
    if success:
        return {"success": True, "message": "Substitution recorded and SmartBoard updated."}
    raise HTTPException(status_code=400, detail="Substitution failed.")


@router.post("/timetable/cancel")
async def cancel_class(data: CancellationRequest):
    """ Cancel a class session for a specific date/slot """
    from app.services.academic_assignment_service import AcademicAssignmentService
    success = await AcademicAssignmentService.mark_class_cancelled(
        data.slot_id, data.date, data.reason
    )
    if success:
        return {"success": True, "message": "Class marked as cancelled and SmartBoard updated."}
@router.get("/infrastructure/smartboards")
async def list_smartboards(institution_id: str):
    """ List all registered hardware for an institution """
    return await AdminService.list_smartboards(institution_id)


@router.post("/infrastructure/smartboards/{device_id}/status")
async def update_smartboard_status(
    device_id: str, 
    data: SmartBoardStatusUpdate,
    current_user: Any = Depends(get_current_user)
):
    """ Approve, Flag, or mark a SmartBoard for Maintenance """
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
    data: ForceClearRequest,
    current_user: Any = Depends(get_current_user)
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
    limit: int = 50, 
    unresolved_only: bool = False,
    current_user: Any = Depends(get_current_user)
):
    """ Institutional Security Audit Log """
    if current_user.role not in ["admin", "super_admin"]:
        raise HTTPException(status_code=403, detail="Admin privileges required.")
        
    return await AdminService.list_security_events(limit, unresolved_only)
