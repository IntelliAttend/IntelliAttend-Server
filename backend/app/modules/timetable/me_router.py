from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.modules.timetable.day_schedule_resolver import DayScheduleResolver

router = APIRouter(prefix="/api/v1/me/timetable", tags=["Me: Timetable"])


@router.get("")
async def my_timetable(
    on_date: str = Query(...),
    section_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    sid = section_id or ctx.section_id
    if not sid:
        raise HTTPException(status_code=400, detail="section_id required")
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    factory = get_session_factory()
    async with factory() as session:
        return await DayScheduleResolver(session).resolve(ctx.institution_id, sid, date.fromisoformat(on_date))
