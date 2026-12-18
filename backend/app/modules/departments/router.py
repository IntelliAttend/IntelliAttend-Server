from fastapi import APIRouter, Depends, HTTPException, status

from app.core.authorization import AuthContext, authorize
from app.modules.departments.schemas import (
    CreateDepartmentRequest,
    DepartmentResponse,
    UpdateDepartmentRequest,
)
from app.modules.departments.service import DepartmentService

router = APIRouter(prefix="/v2/admin/departments", tags=["Admin: Departments"])


@router.get("", response_model=list[DepartmentResponse])
async def list_departments(
    ctx: AuthContext = Depends(authorize()),
):
    return await DepartmentService.list_departments()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_department(
    body: CreateDepartmentRequest,
    ctx: AuthContext = Depends(authorize()),
):
    if not ctx.institution_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_REQUIRED", "message": "No tenant context for this principal."},
        )
    if body.institution_id is not None and body.institution_id != ctx.institution_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_MISMATCH", "message": "institution_id does not match the authenticated tenant."},
        )
    try:
        result = await DepartmentService.create_department(
            body.model_dump(), institution_id=ctx.institution_id
        )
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
    ctx: AuthContext = Depends(authorize()),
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
    ctx: AuthContext = Depends(authorize()),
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
