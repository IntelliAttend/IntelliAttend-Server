from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.students import schemas
from app.modules.students.service import StudentService

router = APIRouter(prefix="/v2/admin/students", tags=["Admin: Students"])


@router.get("", response_model=list[schemas.StudentResponse])
async def list_students(
    limit: int = Query(100, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    department: str | None = Query(None),
    section: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["students:read"],
            min_clearance=1,
        )
    ),
):
    return await StudentService.list_students(
        limit=limit,
        offset=offset,
        department=department,
        section=section,
    )


@router.get("/{student_id}")
async def get_student(
    student_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["students:read"],
            min_clearance=1,
        )
    ),
):
    result = await StudentService.get_student(student_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found")
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_student(
    body: schemas.CreateStudentRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["students:write"],
            min_clearance=2,
        )
    ),
):
    try:
        result = await StudentService.create_student(body.model_dump(exclude_none=True))
        return {"success": True, "student": result}
    except ValueError as e:
        if str(e) == "STUDENT_EXISTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A student with this roll number or email already exists",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{student_id}")
async def update_student(
    student_id: str,
    body: schemas.UpdateStudentRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["students:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await StudentService.update_student(student_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Student updated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to update student.")


@router.delete("/{student_id}")
async def delete_student(
    student_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["students:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await StudentService.delete_student(student_id)
        return {"success": True, "message": "Student archived."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/{student_id}/reset-device", response_model=schemas.ResetDeviceResponse)
async def reset_student_device(
    student_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["attendance:approve"],
            min_clearance=2,
        )
    ),
):
    try:
        await StudentService.reset_device(student_id, ctx.uid)
        return schemas.ResetDeviceResponse(student_id=student_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/{user_id}/toggle-status", response_model=schemas.ToggleStatusResponse)
async def toggle_student_status(
    user_id: str,
    body: schemas.ToggleStatusRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["attendance:approve"],
            min_clearance=2,
        )
    ),
):
    try:
        new_status = await StudentService.toggle_status(user_id, body.current_status, ctx.uid)
        return schemas.ToggleStatusResponse(user_id=user_id, new_status=new_status)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
