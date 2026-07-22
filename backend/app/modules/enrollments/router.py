from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.enrollments.service import EnrollmentService

router = APIRouter(prefix="/v2/admin/enrollments", tags=["Admin: Enrollments"])


@router.get("")
async def list_enrollments(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    student_id: str | None = Query(None),
    course_code: str | None = Query(None),
    section_id: str | None = Query(None),
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["enrollments:read"],
            min_clearance=1,
        )
    ),
):
    return await EnrollmentService.list_enrollments(
        limit=limit,
        offset=offset,
        student_id=student_id,
        course_code=course_code,
        section_id=section_id,
        academic_year=academic_year,
        semester=semester,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_enrollment(
    body: dict,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["enrollments:write"],
            min_clearance=2,
        )
    ),
):
    try:
        result = await EnrollmentService.create_enrollment(body)
        return {"success": True, "enrollment": result}
    except ValueError as e:
        code = str(e)
        status_code = status.HTTP_409_CONFLICT if "DUPLICATE" in code else status.HTTP_404_NOT_FOUND
        raise HTTPException(status_code=status_code, detail=code)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to create enrollment.")


@router.put("/{enrollment_id}")
async def update_enrollment(
    enrollment_id: int,
    body: dict,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["enrollments:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await EnrollmentService.update_enrollment(enrollment_id, body)
        return {"success": True, "message": "Enrollment updated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to update enrollment.")


@router.delete("/{enrollment_id}")
async def delete_enrollment(
    enrollment_id: int,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["enrollments:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await EnrollmentService.delete_enrollment(enrollment_id)
        return {"success": True, "message": "Enrollment deleted."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to delete enrollment.")
