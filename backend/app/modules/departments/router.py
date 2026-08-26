from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.departments.schemas import (
    CreateDepartmentRequest,
    DepartmentResponse,
    UpdateDepartmentRequest,
)
from app.modules.departments.service import DepartmentService

router = APIRouter(prefix="/v2/admin/departments", tags=["Admin: Departments"])


@router.get("", response_model=list[DepartmentResponse])
async def list_departments(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:read"],
            min_clearance=1,
        )
    ),
):
    return await DepartmentService.list_departments()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_department(
    body: CreateDepartmentRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        result = await DepartmentService.create_department(body.model_dump())
        return {"success": True, "department": result}
    except ValueError as e:
        if str(e) == "DEPARTMENT_EXISTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A department with this ID already exists",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{dept_id}")
async def update_department(
    dept_id: str,
    body: UpdateDepartmentRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await DepartmentService.update_department(dept_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Department updated"}
    except ValueError as e:
        if str(e) == "DEPARTMENT_NOT_FOUND":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Department not found"
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{dept_id}")
async def delete_department(
    dept_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await DepartmentService.delete_department(dept_id)
        return {"success": True, "message": "Department deleted"}
    except ValueError as e:
        if str(e) == "DEPARTMENT_NOT_FOUND":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Department not found"
            )
        if str(e) == "DEPARTMENT_HAS_PROGRAMS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete department with active academic programs",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
