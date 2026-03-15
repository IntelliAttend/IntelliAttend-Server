"""
Admin API - Institutional Onboarding and Management
"""


from fastapi import APIRouter, HTTPException

from app.schemas.admin_schema import (
    BlockCreate,
    DatabaseSnapshot,
    DepartmentCreate,
    DepartmentResponse,
    FacultyOnboarding,
    InstitutionOnboarding,
    RoomOnboarding,
    SectionCreate,
    StudentOnboarding,
    SubjectCreate,
)
from app.services.admin_service import AdminService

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
