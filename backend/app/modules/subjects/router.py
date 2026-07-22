from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.subjects.service import SubjectService

router = APIRouter(prefix="/v2/admin/subjects", tags=["Admin: Subjects"])


@router.get("")
async def list_subjects(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:read"],
            min_clearance=1,
        )
    ),
):
    return await SubjectService.list_subjects()


@router.get("/{code}")
async def get_subject(
    code: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:read"],
            min_clearance=1,
        )
    ),
):
    result = await SubjectService.get_subject(code)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    return result


@router.put("/{code}")
async def update_subject(
    code: str,
    body: dict,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await SubjectService.update_subject(code, body)
        return {"success": True, "message": "Subject updated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to update subject.")


@router.delete("/{code}")
async def delete_subject(
    code: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await SubjectService.delete_subject(code)
        return {"success": True, "message": "Subject deleted."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to delete subject.")
