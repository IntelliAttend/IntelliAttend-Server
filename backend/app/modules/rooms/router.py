from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.rooms import schemas
from app.modules.rooms.service import RoomService

router = APIRouter(prefix="/v2/admin/rooms", tags=["Admin: Rooms"])


@router.get("")
async def list_rooms(
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra", "academic"],
        required_scopes=["rooms:read"],
        min_clearance=1,
    )),
):
    return await RoomService.list_rooms()


@router.put("/{room_id}/gps", response_model=schemas.GPSUpdateResponse)
async def update_room_gps(
    room_id: str,
    body: schemas.GPSUpdateRequest,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra"],
        required_scopes=["rooms:write"],
        min_clearance=2,
    )),
):
    try:
        await RoomService.update_gps(room_id, body.lat, body.lng, body.radius)
        return schemas.GPSUpdateResponse(room_id=room_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
