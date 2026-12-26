from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import request_scope
from app.modules.subjects.service import SubjectService

router = APIRouter(prefix="/v2/admin/subjects", tags=["Admin: Subjects"])


@router.get("")
async def list_subjects(
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
    return await SubjectService.list_subjects(resource_ids=resource_ids)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_subject(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        result = await SubjectService.create_subject(body)
        return {"success": True, "subject": result}
    except ValueError as e:
        message = str(e)
        if message == "SUBJECT_EXISTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A course with this code already exists",
            )
        if message == "DEPARTMENT_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=message)
        if message == "TENANT_MISMATCH":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=message)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)


@router.post("/{code}/offerings", status_code=status.HTTP_201_CREATED)
async def add_offering(code: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE]))):
    try:
        return {"success": True, "offering": await SubjectService.add_offering(code, body)}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.delete("/{code}/offerings/{offering_id}")
async def remove_offering(
    code: str, offering_id: int, ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE]))
):
    try:
        await SubjectService.remove_offering(code, offering_id)
        return {"success": True}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e


@router.get("/{code}")
async def get_subject(
    code: str,
    ctx: AuthContext = Depends(authorize()),
):
    result = await SubjectService.get_subject(code)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    return result


@router.put("/{code}")
async def update_subject(
    code: str,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        await SubjectService.update_subject(code, body)
        return {"success": True, "message": "Subject updated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update subject.")


@router.delete("/{code}")
async def delete_subject(
    code: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        await SubjectService.delete_subject(code)
        return {"success": True, "message": "Subject deleted."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to delete subject.")
