"""
Admin Reports Router — Attendance Excel Export
"""

import logging
from datetime import date

from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import StreamingResponse

from app.core.security import get_active_user
from app.services.academic.attendance_export_service import generate_attendance_excel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/reports", tags=["Admin: Reports"])


@router.get("/attendance-export")
async def export_attendance(
    section_id: str = Query(..., description="Section ID (e.g. CSE-AIML-A_2026)"),
    start_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    _user=Depends(get_active_user),
):
    """Generate and download attendance Excel for a section."""
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    if start > end:
        raise HTTPException(status_code=400, detail="start_date must be before end_date")

    try:
        excel_bytes = await generate_attendance_excel(section_id, start, end)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Failed to generate attendance export")
        raise HTTPException(status_code=500, detail="Failed to generate attendance report")

    filename = f"attendance_{section_id}_{start_date}_{end_date}.xlsx"

    return StreamingResponse(
        iter([excel_bytes]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )
