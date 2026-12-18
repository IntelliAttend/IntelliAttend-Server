from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import request_scope, scoped_section_ids
from app.modules.enrollments.service import EnrollmentService

router = APIRouter(prefix="/v2/admin/enrollments", tags=["Admin: Enrollments"])


@router.get("")
async def list_enrollments(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    student_id: str | None = Query(None),
    course_code: str | None = Query(None),
    section_id: str | None = Query(None),
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
    return await EnrollmentService.list_enrollments(
        limit=limit,
        offset=offset,
        student_id=student_id,
        course_code=course_code,
        section_id=section_id,
        academic_year=academic_year,
        semester=semester,
        section_ids=section_ids,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_enrollment(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_ENROL, Permission.STUDENT_CREATE], any_of=True)),
):
    try:
        result = await EnrollmentService.create_enrollment(body)
        return {"success": True, "enrollment": result}
    except ValueError as e:
        code = str(e)
        status_code = status.HTTP_409_CONFLICT if "DUPLICATE" in code else status.HTTP_404_NOT_FOUND
        raise HTTPException(status_code=status_code, detail=code)
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to create enrollment.")


@router.put("/{enrollment_id}")
async def update_enrollment(
    enrollment_id: int,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_ENROL, Permission.STUDENT_CREATE], any_of=True)),
):
    try:
        await EnrollmentService.update_enrollment(enrollment_id, body)
        return {"success": True, "message": "Enrollment updated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update enrollment.")


@router.delete("/{enrollment_id}")
async def delete_enrollment(
    enrollment_id: int,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_ENROL, Permission.STUDENT_CREATE], any_of=True)),
):
    try:
        await EnrollmentService.delete_enrollment(enrollment_id)
        return {"success": True, "message": "Enrollment deleted."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to delete enrollment.")
