from fastapi import APIRouter, Depends, Query

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.faculties.service import FacultyService

router = APIRouter(prefix="/v2/admin/faculties", tags=["Admin: Faculties"])


@router.get("")
async def list_faculties(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    department: str | None = Query(None),
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic", "infra"],
        required_scopes=["faculty:read"],
        min_clearance=1,
    )),
):
    return await FacultyService.list_faculties(
        limit=limit, offset=offset, department=department,
    )
