from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import request_scope, scoped_section_ids
from app.modules.timetable import schemas
from app.modules.timetable.service import TimetableService

router = APIRouter(prefix="/v2/admin/timetable-slots", tags=["Admin: Timetable"])


@router.get("", response_model=list[schemas.TimetableSlotResponse])
async def list_slots(
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
    return await TimetableService.list_slots(section_ids=section_ids)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_slot(
    body: schemas.TimetableSlotCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True)),
):
    try:
        slot_id = await TimetableService.create_slot(body.model_dump(by_alias=True))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return {"id": slot_id, "message": "Timetable slot created"}


@router.put("/{slot_id}")
async def update_slot(
    slot_id: str,
    body: schemas.TimetableSlotUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True)),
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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True)),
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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True)),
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
