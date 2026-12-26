"""Guest registration, temporary bed approval and check-in/check-out endpoints."""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.tenancy.capabilities import Capability
from app.core.time import today as tenant_today
from app.modules.access.dependencies import ContextualAccess, require_capability
from app.modules.hostel import schemas
from app.modules.hostel.operations_service import HostelOperationsService

router = APIRouter(prefix="/operations", tags=["Hostel: Guest Beds"])

_ERROR_STATUS: dict[str, int] = {
    "HOSTEL_REQUIRED": status.HTTP_400_BAD_REQUEST,
    "HOSTEL_SCOPE_DENIED": status.HTTP_403_FORBIDDEN,
    "HOSTEL_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "INVALID_BED_WINDOW": status.HTTP_400_BAD_REQUEST,
    "INVALID_GUEST_WINDOW": status.HTTP_400_BAD_REQUEST,
    "INVALID_DECISION": status.HTTP_400_BAD_REQUEST,
    "SEAT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "TEMPORARY_BED_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "TEMPORARY_BED_ALREADY_DECIDED": status.HTTP_409_CONFLICT,
    "TEMPORARY_BED_NOT_APPROVED": status.HTTP_409_CONFLICT,
    "TEMPORARY_BED_WINDOW_MISMATCH": status.HTTP_400_BAD_REQUEST,
    "PERMANENT_STUDENT_PROTECTED": status.HTTP_409_CONFLICT,
    "APPROVED_LEAVE_REQUIRED": status.HTTP_409_CONFLICT,
    "APPROVED_TEMPORARY_BED_REQUIRED": status.HTTP_409_CONFLICT,
    "BED_ALREADY_BOOKED": status.HTTP_409_CONFLICT,
    "GUEST_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "GUEST_HOSTEL_MISMATCH": status.HTTP_400_BAD_REQUEST,
    "ALLOCATION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "GUEST_ALLOCATION_ALREADY_DECIDED": status.HTTP_409_CONFLICT,
    "GUEST_ALLOCATION_ALREADY_CLOSED": status.HTTP_409_CONFLICT,
    "GUEST_ALLOCATION_NOT_APPROVED": status.HTTP_409_CONFLICT,
    "GUEST_NOT_CHECKED_IN": status.HTTP_409_CONFLICT,
}


def _fail(error: ValueError) -> None:
    code = str(error)
    raise HTTPException(
        status_code=_ERROR_STATUS.get(code, status.HTTP_400_BAD_REQUEST),
        detail={"error_code": code},
    )


def _tenant(access: ContextualAccess) -> str:
    return access.tenant_id


# ── Temporary beds ─────────────────────────────────────────────────────────


@router.get("/temporary-beds/eligible")
async def eligible_beds(
    valid_from: datetime,
    valid_until: datetime,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_BED_AVAILABILITY_VIEW)),
):
    try:
        return await HostelOperationsService.eligible_beds(
            _tenant(access), access.hostel_id, hostel_id, valid_from, valid_until
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/temporary-beds", response_model=list[schemas.TemporaryBedResponse])
async def list_temporary_beds(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_BED_AVAILABILITY_VIEW)),
):
    try:
        return await HostelOperationsService.list_temporary_beds(
            _tenant(access), access.hostel_id, hostel_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/temporary-beds", status_code=status.HTTP_201_CREATED, response_model=schemas.TemporaryBedResponse)
async def request_temporary_bed(
    body: schemas.TemporaryBedCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_BED_AVAILABILITY_VIEW)),
):
    try:
        return await HostelOperationsService.request_temporary_bed(
            _tenant(access), access.hostel_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/temporary-beds/{availability_id}/decision", response_model=schemas.TemporaryBedResponse)
async def decide_temporary_bed(
    availability_id: str,
    body: schemas.TemporaryBedDecision,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_BED_AVAILABILITY_APPROVE)),
):
    try:
        return await HostelOperationsService.decide_temporary_bed(
            _tenant(access), access.hostel_id, availability_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


# ── Guest records ──────────────────────────────────────────────────────────


@router.get("/guests", response_model=list[schemas.GuestRecordResponse])
async def list_guests(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.list_guests(_tenant(access), access.hostel_id, hostel_id)
    except ValueError as exc:
        _fail(exc)


@router.post("/guests", status_code=status.HTTP_201_CREATED, response_model=schemas.GuestRecordResponse)
async def create_guest(
    body: schemas.GuestRecordCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.create_guest(
            _tenant(access), access.hostel_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/guests/{guest_id}", response_model=schemas.GuestRecordResponse)
async def update_guest(
    guest_id: str,
    body: schemas.GuestRecordUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.update_guest(
            _tenant(access), access.hostel_id, guest_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


# ── Guest allocations ──────────────────────────────────────────────────────


@router.get("/guest-allocations", response_model=list[schemas.GuestAllocationResponse])
async def list_allocations(
    allocation_status: str | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.list_allocations(
            _tenant(access), access.hostel_id, hostel_id, allocation_status
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/guest-allocations", status_code=status.HTTP_201_CREATED, response_model=schemas.GuestAllocationResponse)
async def create_allocation(
    body: schemas.GuestAllocationCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.create_allocation(
            _tenant(access), access.hostel_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/guest-allocations/{allocation_id}/decision", response_model=schemas.GuestAllocationResponse)
async def decide_allocation(
    allocation_id: str,
    body: schemas.GuestDecision,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_BED_AVAILABILITY_APPROVE)),
):
    try:
        return await HostelOperationsService.decide_allocation(
            _tenant(access), access.hostel_id, allocation_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/guest-allocations/{allocation_id}/check-in", response_model=schemas.GuestAllocationResponse)
async def check_in(
    allocation_id: str,
    body: schemas.GuestCheckIn,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.check_in(
            _tenant(access), access.hostel_id, allocation_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/guest-allocations/{allocation_id}/check-out", response_model=schemas.GuestAllocationResponse)
async def check_out(
    allocation_id: str,
    body: schemas.GuestCheckOut,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.check_out(
            _tenant(access), access.hostel_id, allocation_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/guest-allocations/{allocation_id}/expire", response_model=schemas.GuestAllocationResponse)
async def expire_allocation(
    allocation_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_GUEST_MANAGE)),
):
    try:
        return await HostelOperationsService.expire(
            _tenant(access), access.hostel_id, allocation_id, access.user_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Dashboard + guest reports ──────────────────────────────────────────────


@router.get("/dashboard", response_model=schemas.HostelOperationsDashboardResponse)
async def operations_dashboard(
    day: date = tenant_today(),
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    try:
        return await HostelOperationsService.operations_dashboard(
            _tenant(access), access.hostel_id, hostel_id, day
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/reports/{report}", response_model=schemas.HostelOperationsReportResponse)
async def operations_report(
    report: str,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_REPORT_VIEW)),
):
    if report not in (
        "guests",
        "checkins",
        "temporary_allocations",
        "room_occupancy",
        "bed_utilization",
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"error_code": "REPORT_NOT_FOUND"})
    try:
        return await HostelOperationsService.simple_report(
            _tenant(access), access.hostel_id, hostel_id, report
        )
    except ValueError as exc:
        _fail(exc)
