"""
Admin Holidays Router — CRUD for institution holidays.
"""

import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.calendar_day import CalendarDay

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/holidays", tags=["Admin: Holidays"])


class HolidayCreate(BaseModel):
    date: str  # YYYY-MM-DD
    name: str
    kind: str = "holiday"  # holiday | working | exam | event
    follows_day: int | None = None  # 1=Mon..7=Sun substitution rule


class HolidayBulkCreate(BaseModel):
    holidays: list[HolidayCreate]


@router.get("")
async def list_holidays(
    year: int | None = Query(None, description="Filter by year"),
    ctx: AuthContext = Depends(authorize()),
):
    """List holidays for the current institution."""
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(CalendarDay), CalendarDay).where(CalendarDay.institution_id == ctx.institution_id)
        if year:
            from sqlalchemy import extract

            stmt = stmt.where(extract("year", CalendarDay.date) == year)
        stmt = stmt.order_by(CalendarDay.date)
        result = await session.execute(stmt)
        holidays = result.scalars().all()
        return [
            {
                "id": h.id,
                "date": h.date.isoformat(),
                "name": h.name,
            }
            for h in holidays
        ]


@router.post("")
async def create_holiday(
    body: HolidayCreate,
    ctx: AuthContext = Depends(authorize()),
):
    """Add a single holiday."""
    try:
        d = date.fromisoformat(body.date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    factory = get_session_factory()
    async with factory() as session:
        # Check for duplicate
        existing = await session.execute(
            scope_select(select(CalendarDay), CalendarDay).where(
                CalendarDay.institution_id == ctx.institution_id,
                CalendarDay.date == d,
                CalendarDay.scope_type == "institution",
            )
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Holiday already exists for this date")

        holiday = CalendarDay(
            institution_id=ctx.institution_id,
            date=d,
            name=body.name,
            kind=body.kind,
            follows_day=body.follows_day,
        )
        session.add(holiday)
        await session.commit()
        await session.refresh(holiday)
        return {"id": holiday.id, "date": holiday.date.isoformat(), "name": holiday.name}


@router.post("/bulk")
async def create_holidays_bulk(
    body: HolidayBulkCreate,
    ctx: AuthContext = Depends(authorize()),
):
    """Add multiple holidays at once."""
    factory = get_session_factory()
    async with factory() as session:
        created = []
        skipped = []
        for h in body.holidays:
            try:
                d = date.fromisoformat(h.date)
            except ValueError:
                skipped.append({"date": h.date, "reason": "invalid date format"})
                continue

            existing = await session.execute(
                scope_select(select(CalendarDay), CalendarDay).where(
                    CalendarDay.institution_id == ctx.institution_id,
                    CalendarDay.date == d,
                )
            )
            if existing.scalar_one_or_none():
                skipped.append({"date": h.date, "reason": "already exists"})
                continue

            holiday = CalendarDay(
                institution_id=ctx.institution_id,
                date=d,
                name=h.name,
                kind=h.kind,
                follows_day=h.follows_day,
            )
            session.add(holiday)
            created.append({"date": h.date, "name": h.name})

        await session.commit()
        return {"created": len(created), "skipped": len(skipped), "details": skipped}


@router.delete("/{holiday_id}")
async def delete_holiday(
    holiday_id: int,
    ctx: AuthContext = Depends(authorize()),
):
    """Delete a holiday."""
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(
            delete(CalendarDay).where(
                CalendarDay.id == holiday_id,
                CalendarDay.institution_id == ctx.institution_id,
            )
        )
        await session.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Holiday not found")
        return {"deleted": True}
