from fastapi import APIRouter, Depends

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.subjects.service import SubjectService

router = APIRouter(prefix="/v2/admin/subjects", tags=["Admin: Subjects"])


@router.get("")
async def list_subjects(
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic", "infra"],
        required_scopes=["timetable:read"],
        min_clearance=1,
    )),
):
    return await SubjectService.list_subjects()
