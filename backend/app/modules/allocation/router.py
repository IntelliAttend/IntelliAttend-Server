from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.core.tenancy.errors import TenantMismatchError
from app.modules.allocation.schemas import (
    AllocationBulkCreate,
    AllocationCreate,
    AllocationUpdate,
)
from app.modules.allocation.service import AllocationService

router = APIRouter(prefix="/v2/admin/allocations", tags=["Admin: Allocations"])


@router.get("")
async def list_allocations(
    institution_id: str | None = Query(None),
    faculty_id: str | None = Query(None),
    course_code: str | None = Query(None),
    section_id: str | None = Query(None),
    semester: int | None = Query(None, ge=1, le=8),
    academic_year: str | None = Query(None),
    is_active: bool = Query(True),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_VIEW])),
):
    return await AllocationService.list_allocations(
        institution_id=institution_id,
        faculty_id=faculty_id,
        course_code=course_code,
        section_id=section_id,
        semester=semester,
        academic_year=academic_year,
        is_active=is_active,
        limit=limit,
        offset=offset,
    )


@router.get("/{allocation_id}")
async def get_allocation(
    allocation_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_VIEW])),
):
    result = await AllocationService.get_allocation(allocation_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Allocation not found")
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_allocation(
    body: AllocationCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        result = await AllocationService.create_allocation(body.model_dump())
        return {"success": True, "allocation": result}
    except TenantMismatchError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_MISMATCH", "message": e.message},
        ) from None
    except ValueError as e:
        code = str(e)
        status_code = status.HTTP_409_CONFLICT if "DUPLICATE" in code else status.HTTP_404_NOT_FOUND
        raise HTTPException(status_code=status_code, detail=code)


@router.post("/bulk", status_code=status.HTTP_201_CREATED)
async def bulk_create_allocations(
    body: AllocationBulkCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        created = await AllocationService.bulk_create_allocations(body.model_dump())
    except TenantMismatchError as e:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_MISMATCH", "message": e.message},
        ) from None
    return {"success": True, "count": len(created), "allocations": created}


@router.put("/{allocation_id}")
async def update_allocation(
    allocation_id: str,
    body: AllocationUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        result = await AllocationService.update_allocation(
            allocation_id, body.model_dump(exclude_unset=True)
        )
        return {"success": True, "allocation": result}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.delete("/{allocation_id}")
async def delete_allocation(
    allocation_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.COURSE_CREATE])),
):
    try:
        await AllocationService.delete_allocation(allocation_id)
        return {"success": True, "message": "Allocation deactivated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
