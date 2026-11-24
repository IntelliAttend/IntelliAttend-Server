from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.tenancy.quotas import gated_quota
from app.modules.faculties import schemas
from app.modules.faculties.service import FacultyService

router = APIRouter(prefix="/v2/admin/faculties", tags=["Admin: Faculties"])


@router.get("", response_model=list[schemas.FacultyResponse])
async def list_faculties(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    department: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    return await FacultyService.list_faculties(
        limit=limit,
        offset=offset,
        department=department,
    )


@router.get("/{faculty_id}")
async def get_faculty(
    faculty_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    result = await FacultyService.get_faculty(faculty_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Faculty not found")
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_faculty(
    body: schemas.CreateFacultyRequest,
    ctx: AuthContext = Depends(authorize()),
    _quota: AuthContext = Depends(gated_quota("staff_seats")),
):
    try:
        result = await FacultyService.create_faculty(body.model_dump(exclude_none=True))
        return result
    except ValueError as e:
        if str(e) == "EMAIL_EXISTS":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already exists")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{faculty_id}")
async def update_faculty(
    faculty_id: str,
    body: schemas.UpdateFacultyRequest,
    ctx: AuthContext = Depends(authorize()),
):
    try:
        await FacultyService.update_faculty(faculty_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Faculty updated."}
    except ValueError as e:
        if str(e) == "FACULTY_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Faculty not found")
        if str(e) == "EMAIL_EXISTS":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already in use")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{faculty_id}")
async def delete_faculty(
    faculty_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    try:
        await FacultyService.delete_faculty(faculty_id)
        return {"success": True, "message": "Faculty deleted."}
    except ValueError as e:
        if str(e) == "FACULTY_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Faculty not found")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
