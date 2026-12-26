"""Hostel attendance endpoints backed by the canonical Attendance Engine."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.tenancy.capabilities import Capability
from app.core.time import today as tenant_today
from app.modules.access.dependencies import ContextualAccess, require_capability
from app.modules.hostel import schemas
from app.modules.hostel.attendance_integration_service import HostelAttendanceIntegration

router = APIRouter(prefix="/attendance", tags=["Hostel: Canonical Attendance"])

_ERROR_STATUS = {
    "HOSTEL_REQUIRED": status.HTTP_400_BAD_REQUEST,
    "ROOM_REQUIRED": status.HTTP_400_BAD_REQUEST,
    "SESSION_NOT_HOSTEL": status.HTTP_409_CONFLICT,
    "SESSION_CREATE_FAILED": status.HTTP_409_CONFLICT,
    "STUDENT_NOT_IN_HOSTEL": status.HTTP_400_BAD_REQUEST,
    "NO_ATTENDANCE_RECORDS": status.HTTP_400_BAD_REQUEST,
}


def _tenant(access: ContextualAccess) -> str:
    return access.tenant_id


def _fail(error: ValueError) -> None:
    code = str(error)
    raise HTTPException(
        status_code=_ERROR_STATUS.get(code, status.HTTP_400_BAD_REQUEST),
        detail={"error_code": code},
    )


@router.get("/roster", response_model=list[schemas.HostelAttendanceStudent])
async def roster(
    day: date = tenant_today(),
    room_id: str | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.ATTENDANCE_VIEW)),
):
    try:
        return await HostelAttendanceIntegration.roster(
            _tenant(access), access.hostel_id, hostel_id, day, room_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/session")
async def open_session(
    day: date,
    room_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.ATTENDANCE_MARK)),
):
    try:
        session_id = await HostelAttendanceIntegration.open_session(
            _tenant(access), access.hostel_id, access.user_id, day, room_id
        )
    except ValueError as exc:
        _fail(exc)
    return {"session_id": session_id}


@router.post("/marks")
async def save_marks(
    body: schemas.HostelAttendanceSaveRequest,
    access: ContextualAccess = Depends(require_capability(Capability.ATTENDANCE_MARK)),
):
    try:
        return await HostelAttendanceIntegration.save_marks(
            _tenant(access),
            access,
            body.attendance_date,
            body.room_id,
            [row.model_dump() for row in body.records],
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/summary", response_model=schemas.HostelAttendanceSummaryResponse)
async def summary(
    day: date = tenant_today(),
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.ATTENDANCE_VIEW)),
):
    try:
        return await HostelAttendanceIntegration.summary(
            _tenant(access), access.hostel_id, hostel_id, day
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/history", response_model=list[schemas.HostelAttendanceHistoryRow])
async def history(
    start: date,
    end: date,
    student_id: str | None = None,
    room_id: str | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.ATTENDANCE_VIEW)),
):
    try:
        return await HostelAttendanceIntegration.history(
            _tenant(access), access.hostel_id, hostel_id, start, end, student_id, room_id
        )
    except ValueError as exc:
        _fail(exc)
