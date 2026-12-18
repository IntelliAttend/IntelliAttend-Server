from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.modules.timetable.day_schedule_resolver import DayScheduleResolver
from app.modules.timetable.resolver import TimetableResolver
from app.modules.timetable.version_service import TimetableVersionService

router = APIRouter(prefix="/v2/admin/timetable-versions", tags=["V2 Admin: Timetable Versions"])


@router.get("")
async def list_versions(section_id: str, ctx: AuthContext = Depends(authorize())):
    return await TimetableVersionService.list_versions(section_id)


@router.post("", status_code=201)
async def create_draft(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True))):
    vid = await TimetableVersionService.create_draft(
        section_id=body["section_id"],
        term_id=body.get("term_id"),
        grid_id=body.get("grid_id"),
        source_version_id=body.get("source_version_id"),
        created_by=ctx.user_id if hasattr(ctx, "user_id") else None,
        notes=body.get("notes"),
    )
    return {"id": vid}


@router.get("/resolve")
async def resolve(section_id: str, on_date: str = Query(...), ctx: AuthContext = Depends(authorize())):

    factory = get_session_factory()
    async with factory() as session:
        tenant_id = ctx.institution_id
        d = date.fromisoformat(on_date)
        return await TimetableResolver(session).resolve(tenant_id, section_id, d)


@router.get("/day-schedule")
async def day_schedule(section_id: str, on_date: str = Query(...), ctx: AuthContext = Depends(authorize())):

    factory = get_session_factory()
    async with factory() as session:
        tenant_id = ctx.institution_id
        d = date.fromisoformat(on_date)
        return await DayScheduleResolver(session).resolve(tenant_id, section_id, d)


@router.get("/{version_id}")
async def get_version(version_id: str, ctx: AuthContext = Depends(authorize())):
    v = await TimetableVersionService.get_version(version_id)
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    return v


@router.put("/{version_id}/entries")
async def upsert_entry(version_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True))):
    await TimetableVersionService.upsert_entry(
        version_id=version_id,
        day_of_week=body["day_of_week"],
        period_number=body.get("period_number"),
        period_id=body.get("period_id"),
        entry_kind=body.get("entry_kind", "class"),
        course_code=body.get("course_code"),
        exam_series_id=body.get("exam_series_id"),
        faculty_id=body.get("faculty_id"),
        room_id=body.get("room_id"),
        slot_type=body.get("slot_type", "regular"),
        is_lab=body.get("is_lab", False),
        notes=body.get("notes"),
    )
    return {"message": "ok"}


@router.post("/{version_id}/sync-from-slots")
async def sync_from_slots(version_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True))):
    try:
        return await TimetableVersionService.sync_from_slots(version_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/{version_id}/validate")
async def validate(version_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True))):
    return await TimetableVersionService.validate(version_id)


@router.post("/{version_id}/publish")
async def publish(version_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True))):
    try:
        await TimetableVersionService.publish(
            version_id,
            effective_from=body.get("effective_from"),
            published_by=ctx.user_id if hasattr(ctx, "user_id") else None,
        )
        return {"message": "published"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{version_id}/retire")
async def retire(version_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.TIMETABLE_PUBLISH, Permission.COURSE_CREATE], any_of=True))):
    try:
        await TimetableVersionService.retire(version_id)
        return {"message": "retired"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
