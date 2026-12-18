from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.scoped import request_scope
from app.modules.rooms import schemas
from app.modules.rooms.service import RoomService

router = APIRouter(prefix="/v2/admin/rooms", tags=["Admin: Rooms"])


def _tenant_id(ctx: AuthContext) -> str:
    """Trusted tenant from the authenticated context (never client-supplied)."""
    if not ctx.institution_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "TENANT_REQUIRED", "message": "No tenant context for this principal."},
        )
    return ctx.institution_id


@router.get("")
async def list_rooms(
    request: Request,
    include_archived: bool = Query(False),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
    return await RoomService.list_rooms(include_archived=include_archived, resource_ids=resource_ids)


@router.get("/{room_id}", response_model=schemas.RoomDetailResponse)
async def get_room(
    room_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    room = await RoomService.get_room_detail(room_id)
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
    return room


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_room(
    body: schemas.CreateRoomRequest,
    ctx: AuthContext = Depends(authorize()),
):
    try:
        result = await RoomService.create_room(body.model_dump(), institution_id=_tenant_id(ctx))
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
    ctx: AuthContext = Depends(authorize()),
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
    ctx: AuthContext = Depends(authorize()),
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
    ctx: AuthContext = Depends(authorize()),
):
    try:
        await RoomService.update_gps(room_id, body.lat, body.lng, body.radius)
        return schemas.GPSUpdateResponse(room_id=room_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
