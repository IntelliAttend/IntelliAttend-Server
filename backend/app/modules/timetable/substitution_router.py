"""Admin/HOD substitution console API."""

from fastapi import APIRouter, Depends, HTTPException

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.timetable.substitution_service import (
    SubstitutionError,
    assign,
    cancel,
    preview,
)

router = APIRouter(prefix="/v2/admin/substitutions", tags=["Admin: Substitutions"])


def _error(exc: SubstitutionError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error_code": exc.code, "message": str(exc)},
    )


@router.get("/preview")
async def preview_substitution(
    leave_request_id: str,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.TIMETABLE_SUBSTITUTE])
    ),
):
    try:
        return await preview(leave_request_id, ctx)
    except SubstitutionError as exc:
        raise _error(exc) from exc


@router.post("")
async def assign_substitution(
    body: dict,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.TIMETABLE_SUBSTITUTE])
    ),
):
    leave_request_id = body.get("leave_request_id")
    substitute_faculty_id = body.get("substitute_faculty_id")
    if not leave_request_id or not substitute_faculty_id:
        raise HTTPException(
            status_code=400,
            detail="leave_request_id and substitute_faculty_id are required",
        )
    try:
        return await assign(
            leave_request_id,
            substitute_faculty_id,
            ctx,
            entry_ids=body.get("entry_ids"),
            dates=body.get("dates"),
            room_id=body.get("room_id"),
        )
    except SubstitutionError as exc:
        raise _error(exc) from exc


@router.delete("/{leave_request_id}")
async def cancel_substitution(
    leave_request_id: str,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.TIMETABLE_SUBSTITUTE])
    ),
):
    try:
        return await cancel(leave_request_id, ctx)
    except SubstitutionError as exc:
        raise _error(exc) from exc
