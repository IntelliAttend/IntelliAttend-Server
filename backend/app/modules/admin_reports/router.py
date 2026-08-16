"""
Admin Reports Router — Attendance Excel Export
"""

import logging
from datetime import date

from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import StreamingResponse

from app.core.security import get_active_user
from app.services.academic.attendance_export_service import (
    generate_attendance_excel,
    list_sections_for_export,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/reports", tags=["Admin: Reports"])


@router.get("/sections")
async def get_available_sections(
    year: str | None = Query(None, description="Filter by academic year (e.g. 2026-27)"),
    _user=Depends(get_active_user),
):
    """List sections available for attendance export."""
    return await list_sections_for_export(year)


@router.get("/attendance-export")
async def export_attendance(
    section_ids: str = Query(..., description="Comma-separated section IDs"),
    start_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    _user=Depends(get_active_user),
):
    """Generate and download attendance Excel for one or more sections.

    For multiple sections, one sheet per section in the same workbook.
    """
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    if start > end:
        raise HTTPException(status_code=400, detail="start_date must be before end_date")

    ids = [s.strip() for s in section_ids.split(",") if s.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="At least one section_id is required")

    try:
        excel_bytes = await generate_attendance_excel(ids, start, end)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Failed to generate attendance export")
        raise HTTPException(status_code=500, detail="Failed to generate attendance report")

    if len(ids) == 1:
        filename = f"attendance_{ids[0]}_{start_date}_{end_date}.xlsx"
    else:
        filename = f"attendance_{len(ids)}_sections_{start_date}_{end_date}.xlsx"

    return StreamingResponse(
        iter([excel_bytes]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
