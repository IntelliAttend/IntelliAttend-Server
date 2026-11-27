from fastapi import APIRouter, Depends, HTTPException, status

from app.core.tenancy.capabilities import Capability
from app.modules.access.dependencies import ContextualAccess, require_capability
from app.modules.hostel import schemas
from app.modules.hostel.hostel_attendance_router import router as hostel_attendance_router
from app.modules.hostel.operations_router import router as operations_router
from app.modules.hostel.plans_router import router as plans_router
from app.modules.hostel.service import HostelService

router = APIRouter(prefix="/api/v1/hostel", tags=["Hostel: Seat Inventory"])

_ERROR_STATUS: dict[str, int] = {
    "HOSTEL_SCOPE_DENIED": status.HTTP_403_FORBIDDEN,
    "HOSTEL_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "BLOCK_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "FLOOR_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "CATEGORY_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "ROOM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SEAT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "ALLOCATION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "STUDENT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "BLOCK_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "CATEGORY_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "FLOOR_EXISTS": status.HTTP_409_CONFLICT,
    "ROOM_EXISTS": status.HTTP_409_CONFLICT,
    "SEAT_EXISTS": status.HTTP_409_CONFLICT,
    "BLOCK_HAS_FLOORS": status.HTTP_409_CONFLICT,
    "FLOOR_HAS_ROOMS": status.HTTP_409_CONFLICT,
    "CATEGORY_HAS_ROOMS": status.HTTP_409_CONFLICT,
    "ROOM_OCCUPIED": status.HTTP_409_CONFLICT,
    "ROOM_HAS_SEATS": status.HTTP_409_CONFLICT,
    "ROOM_CAPACITY_FULL": status.HTTP_409_CONFLICT,
    "SEAT_ALLOCATED": status.HTTP_409_CONFLICT,
    "SEAT_HAS_HISTORY": status.HTTP_409_CONFLICT,
    "SEAT_HAS_BLOCKS": status.HTTP_409_CONFLICT,
    "SEAT_NOT_AVAILABLE": status.HTTP_409_CONFLICT,
    "STUDENT_ALREADY_ALLOCATED": status.HTTP_409_CONFLICT,
    "ALREADY_ALLOCATED": status.HTTP_409_CONFLICT,
}


def _fail(error: ValueError) -> None:
    code = str(error)
    raise HTTPException(
        status_code=_ERROR_STATUS.get(code, status.HTTP_400_BAD_REQUEST),
        detail={"error_code": code},
    )


def _tenant(access: ContextualAccess) -> str:
    return access.tenant_id


# ── Hostels ────────────────────────────────────────────────────────────────


@router.get("/hostels", response_model=list[schemas.HostelOption])
async def list_hostels(
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_hostels(_tenant(access), access.hostel_id)


@router.get("/students", response_model=list[schemas.StudentOption])
async def list_students(
    q: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_ALLOCATE)),
):
    """Tenant-scoped student lookup for the allocation dialog."""
    return await HostelService.list_students(_tenant(access), q)


# ── Blocks ─────────────────────────────────────────────────────────────────


@router.get("/blocks", response_model=list[schemas.BlockResponse])
async def list_blocks(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_blocks(_tenant(access), access.hostel_id, hostel_id)


@router.post("/blocks", status_code=status.HTTP_201_CREATED, response_model=schemas.BlockResponse)
async def create_block(
    body: schemas.BlockCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.create_block(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/blocks/{block_id}", response_model=schemas.BlockResponse)
async def update_block(
    block_id: str,
    body: schemas.BlockUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.update_block(
            _tenant(access), access.hostel_id, block_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/blocks/{block_id}")
async def delete_block(
    block_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        await HostelService.delete_block(_tenant(access), access.hostel_id, block_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Floors ─────────────────────────────────────────────────────────────────


@router.get("/floors", response_model=list[schemas.FloorResponse])
async def list_floors(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_floors(_tenant(access), access.hostel_id, hostel_id)


@router.post("/floors", status_code=status.HTTP_201_CREATED, response_model=schemas.FloorResponse)
async def create_floor(
    body: schemas.FloorCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.create_floor(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/floors/{floor_id}", response_model=schemas.FloorResponse)
async def update_floor(
    floor_id: str,
    body: schemas.FloorUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.update_floor(
            _tenant(access), access.hostel_id, floor_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/floors/{floor_id}")
async def delete_floor(
    floor_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        await HostelService.delete_floor(_tenant(access), access.hostel_id, floor_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Room categories ────────────────────────────────────────────────────────


@router.get("/categories", response_model=list[schemas.CategoryResponse])
async def list_categories(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_categories(_tenant(access), access.hostel_id, hostel_id)


@router.post("/categories", status_code=status.HTTP_201_CREATED, response_model=schemas.CategoryResponse)
async def create_category(
    body: schemas.CategoryCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.create_category(
            _tenant(access), access.hostel_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/categories/{category_id}", response_model=schemas.CategoryResponse)
async def update_category(
    category_id: str,
    body: schemas.CategoryUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.update_category(
            _tenant(access), access.hostel_id, category_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/categories/{category_id}")
async def delete_category(
    category_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        await HostelService.delete_category(_tenant(access), access.hostel_id, category_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Rooms ──────────────────────────────────────────────────────────────────


@router.get("/rooms", response_model=list[schemas.RoomResponse])
async def list_rooms(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_rooms(_tenant(access), access.hostel_id, hostel_id)


@router.post("/rooms", status_code=status.HTTP_201_CREATED, response_model=schemas.RoomResponse)
async def create_room(
    body: schemas.RoomCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.create_room(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/rooms/{room_id}", response_model=schemas.RoomResponse)
async def update_room(
    room_id: str,
    body: schemas.RoomUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.update_room(
            _tenant(access), access.hostel_id, room_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/rooms/{room_id}")
async def delete_room(
    room_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        await HostelService.delete_room(_tenant(access), access.hostel_id, room_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Seats ──────────────────────────────────────────────────────────────────


@router.get("/seats", response_model=list[schemas.SeatResponse])
async def list_seats(
    hostel_id: str | None = None,
    room_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_seats(_tenant(access), access.hostel_id, hostel_id, room_id)


@router.post("/seats", status_code=status.HTTP_201_CREATED, response_model=schemas.SeatResponse)
async def create_seat(
    body: schemas.SeatCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.create_seat(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/seats/{seat_id}", response_model=schemas.SeatResponse)
async def update_seat(
    seat_id: str,
    body: schemas.SeatUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        return await HostelService.update_seat(
            _tenant(access), access.hostel_id, seat_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/seats/{seat_id}")
async def delete_seat(
    seat_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_SEAT_MANAGE)),
):
    try:
        await HostelService.delete_seat(_tenant(access), access.hostel_id, seat_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Availability + dashboard ───────────────────────────────────────────────


@router.get("/availability", response_model=list[schemas.AvailabilityItem])
async def availability(
    hostel_id: str | None = None,
    category_id: str | None = None,
    floor_id: str | None = None,
    status: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.availability(
        _tenant(access), access.hostel_id, hostel_id, category_id, floor_id, status
    )


@router.get("/dashboard", response_model=schemas.DashboardResponse)
async def dashboard(
    hostel_id: str | None = None,
    category_id: str | None = None,
    floor_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.dashboard(
        _tenant(access), access.hostel_id, hostel_id, category_id, floor_id
    )


# ── Allocations ────────────────────────────────────────────────────────────


@router.get("/allocations", response_model=list[schemas.AllocationResponse])
async def list_allocations(
    status: str | None = None,
    student_id: str | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.list_allocations(
        _tenant(access), access.hostel_id, status, student_id, hostel_id
    )


@router.post("/allocations", status_code=status.HTTP_201_CREATED, response_model=schemas.AllocationResponse)
async def allocate(
    body: schemas.AllocateRequest,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_ALLOCATE)),
):
    try:
        return await HostelService.allocate(
            _tenant(access), access.hostel_id, access.user_id,
            body.seat_id, body.student_id, body.remarks,
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/allocations/{allocation_id}/release", response_model=schemas.AllocationResponse)
async def release(
    allocation_id: str,
    body: schemas.ReleaseRequest | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_ALLOCATE)),
):
    try:
        return await HostelService.release(
            _tenant(access), access.hostel_id, allocation_id, access.user_id,
            body.remarks if body else None,
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/allocation-history", response_model=list[schemas.AllocationHistoryResponse])
async def allocation_history(
    seat_id: str | None = None,
    student_id: str | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_VIEW)),
):
    return await HostelService.history(
        _tenant(access), access.hostel_id, seat_id, student_id, hostel_id
    )


router.include_router(plans_router)
router.include_router(operations_router)
router.include_router(hostel_attendance_router)
