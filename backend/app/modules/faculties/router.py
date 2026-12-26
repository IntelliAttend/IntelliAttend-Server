from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import get_required_tenant
from app.core.tenancy.quotas import gated_quota
from app.core.tenancy.scoped import scoped_resources
from app.modules.faculties import schemas
from app.modules.faculties.service import FacultyService

router = APIRouter(prefix="/v2/admin/faculties", tags=["Admin: Faculties"])


@router.get("", response_model=list[schemas.FacultyResponse])
async def list_faculties(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    department: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    # Step 4b: row-level scope. Without X-Org-Unit the existing behaviour is
    # unchanged; with it, only resources inside that subtree are returned.
    resource_ids: set[str] | None = None
    unit = request.headers.get("x-org-unit")
    tctx = get_required_tenant()
    if unit and tctx is not None and tctx.tenant_id:
        factory = get_session_factory()
        async with factory() as session:
            unrestricted, resources = await scoped_resources(
                session, tctx.tenant_id, ctx.user_id, unit
            )
        if not unrestricted:
            resource_ids = resources
    return await FacultyService.list_faculties(
        limit=limit,
        offset=offset,
        department=department,
        resource_ids=resource_ids,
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
    request: Request,
    body: schemas.CreateFacultyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FACULTY_CREATE])),
    _quota: AuthContext = Depends(gated_quota("staff_seats")),
):
    from app.core.tenancy.context import get_required_tenant
    from app.core.tenancy.scoped import assert_department_in_scope

    payload = body.model_dump(exclude_none=True)
    factory = get_session_factory()
    async with factory() as session:
        await assert_department_in_scope(
            session, request, ctx, payload.get("department_id")
        )
    tctx = get_required_tenant()
    try:
        result = await FacultyService.create_faculty(
            payload, actor_id=ctx.user_id,
            institution_id=tctx.tenant_id if tctx else "",
        )
        return result
    except ValueError as e:
        if str(e) == "EMAIL_EXISTS":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already exists")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{faculty_id}")
async def update_faculty(
    faculty_id: str,
    body: schemas.UpdateFacultyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FACULTY_UPDATE])),
):
    try:
        await FacultyService.update_faculty(faculty_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Faculty updated."}
    except ValueError as e:
        if str(e) == "FACULTY_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Faculty not found")
        if str(e) == "EMAIL_EXISTS":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already in use")
        if str(e) == "VERSION_CONFLICT":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Faculty record was changed by someone else. Reload and retry.",
            )
        if str(e) == "EMAIL_CHANGE_NOT_SUPPORTED":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email changes require the dedicated identity-change flow.",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{faculty_id}")
async def delete_faculty(
    faculty_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.FACULTY_UPDATE])),
):
    try:
        await FacultyService.delete_faculty(faculty_id)
        return {"success": True, "message": "Faculty deleted."}
    except ValueError as e:
        if str(e) == "FACULTY_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Faculty not found")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
