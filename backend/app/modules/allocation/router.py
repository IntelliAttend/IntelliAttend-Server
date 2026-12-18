from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.modules.allocation.schemas import (
    AllocationBulkCreate,
    AllocationCreate,
    AllocationUpdate,
)
from app.modules.allocation.service import AllocationService

router = APIRouter(prefix="/v2/admin/allocations", tags=["Admin: Allocations"])


def _tenant_id(ctx: AuthContext) -> str:
    """Trusted tenant from the authenticated context — never from the client.

    Platform principals have no tenant; tenant-scoped operations deny them
    rather than guessing a scope.
    """
    if not ctx.institution_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_REQUIRED", "message": "No tenant context for this principal."},
        )
    return ctx.institution_id


def _reject_forged_institution(body_institution_id: str | None, tenant_id: str) -> None:
    if body_institution_id is not None and body_institution_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_MISMATCH", "message": "institution_id does not match the authenticated tenant."},
        )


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
    ctx: AuthContext = Depends(authorize()),
):
    # Tenant is ALWAYS the authenticated context. The legacy institution_id
    # query param is accepted for compatibility but never widens scope.
    return await AllocationService.list_allocations(
        institution_id=_tenant_id(ctx),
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
    ctx: AuthContext = Depends(authorize()),
):
    result = await AllocationService.get_allocation(allocation_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Allocation not found")
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_allocation(
    body: AllocationCreate,
    ctx: AuthContext = Depends(authorize()),
):
    tenant_id = _tenant_id(ctx)
    _reject_forged_institution(body.institution_id, tenant_id)
    data = body.model_dump()
    data["institution_id"] = tenant_id
    try:
        result = await AllocationService.create_allocation(data, institution_id=tenant_id)
        return {"success": True, "allocation": result}
    except ValueError as e:
        code = str(e)
        status_code = status.HTTP_409_CONFLICT if "DUPLICATE" in code else status.HTTP_404_NOT_FOUND
        raise HTTPException(status_code=status_code, detail=code)


@router.post("/bulk", status_code=status.HTTP_201_CREATED)
async def bulk_create_allocations(
    body: AllocationBulkCreate,
    ctx: AuthContext = Depends(authorize()),
):
    tenant_id = _tenant_id(ctx)
    _reject_forged_institution(body.institution_id, tenant_id)
    data = body.model_dump()
    data["institution_id"] = tenant_id
    created = await AllocationService.bulk_create_allocations(data, institution_id=tenant_id)
    return {"success": True, "count": len(created), "allocations": created}


@router.put("/{allocation_id}")
async def update_allocation(
    allocation_id: str,
    body: AllocationUpdate,
    ctx: AuthContext = Depends(authorize()),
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
    ctx: AuthContext = Depends(authorize()),
):
    try:
        await AllocationService.delete_allocation(allocation_id)
        return {"success": True, "message": "Allocation deactivated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
