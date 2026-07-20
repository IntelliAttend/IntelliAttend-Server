from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.rooms import schemas
from app.modules.rooms.service import RoomService

router = APIRouter(prefix="/v2/admin/rooms", tags=["Admin: Rooms"])


@router.get("")
async def list_rooms(
    include_archived: bool = Query(False),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["rooms:read"],
            min_clearance=1,
        )
    ),
):
    return await RoomService.list_rooms(include_archived=include_archived)


@router.get("/{room_id}", response_model=schemas.RoomDetailResponse)
async def get_room(
    room_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["rooms:read"],
            min_clearance=1,
        )
    ),
):
    room = await RoomService.get_room_detail(room_id)
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
    return room


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_room(
    body: schemas.CreateRoomRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["rooms:write"],
            min_clearance=2,
        )
    ),
):
    try:
        result = await RoomService.create_room(body.model_dump())
        return {"success": True, "room": result}
    except ValueError as e:
        if str(e) == "ROOM_EXISTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A room with this number already exists in this building",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{room_id}")
async def update_room(
    room_id: str,
    body: schemas.UpdateRoomRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["rooms:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await RoomService.update_room(room_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Room updated"}
    except ValueError as e:
        if str(e) == "ROOM_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{room_id}")
async def delete_room(
    room_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra"],
            required_scopes=["rooms:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await RoomService.delete_room(room_id)
        return {"success": True, "message": "Room archived"}
    except ValueError as e:
        if str(e) == "ROOM_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
        if str(e) == "ROOM_HAS_ACTIVE_SESSIONS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot archive room with active sessions",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{room_id}/gps", response_model=schemas.GPSUpdateResponse)
async def update_room_gps(
    room_id: str,
    body: schemas.GPSUpdateRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra"],
            required_scopes=["rooms:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await RoomService.update_gps(room_id, body.lat, body.lng, body.radius)
        return schemas.GPSUpdateResponse(room_id=room_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
