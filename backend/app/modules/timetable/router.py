from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.timetable import schemas
from app.modules.timetable.service import TimetableService

router = APIRouter(prefix="/v2/admin/timetable-slots", tags=["Admin: Timetable"])


@router.get("", response_model=list[schemas.TimetableSlotResponse])
async def list_slots(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:read"],
            min_clearance=1,
        )
    ),
):
    return await TimetableService.list_slots()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_slot(
    body: schemas.TimetableSlotCreate,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    slot_id = await TimetableService.create_slot(body.model_dump(by_alias=True))
    return {"id": slot_id, "message": "Timetable slot created"}


@router.put("/{slot_id}")
async def update_slot(
    slot_id: str,
    body: schemas.TimetableSlotUpdate,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await TimetableService.update_slot(
            slot_id, body.model_dump(by_alias=True, exclude_none=True)
        )
        return {"message": "Timetable slot updated"}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.delete("/{slot_id}")
async def delete_slot(
    slot_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await TimetableService.delete_slot(slot_id)
        return {"message": "Timetable slot deleted"}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/{slot_id}/override", status_code=status.HTTP_201_CREATED)
async def create_override(
    slot_id: str,
    body: schemas.TimetableOverrideRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await TimetableService.create_or_update_override(
            slot_id=slot_id,
            date_str=body.date,
            faculty_id=body.faculty_id,
            room_id=body.room_id,
        )
        return {"message": "Ad-hoc override created/updated"}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
