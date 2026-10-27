"""
Students API — simple endpoint for SmartBoard and Faculty to fetch students by section.
"""

import logging

from fastapi import APIRouter, Query

from app.core.database import get_session_factory

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["Students"])


@router.get("/students")
async def list_students_by_section(
    section_id: str = Query(..., description="Section ID to fetch students for"),
    status: str = Query("active", description="Filter by status"),
):
    """Fetch students by section ID. Used by SmartBoard and Faculty apps."""
    from sqlalchemy import select

    from app.models.student_profile import StudentProfile
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as db:
        stmt = (
            select(
                User.id,
                User.name,
                User.email,
                StudentProfile.roll_number,
                StudentProfile.section_id,
            )
            .join(StudentProfile, User.id == StudentProfile.user_id)
            .where(StudentProfile.section_id == section_id)
            .where(User.is_active.is_(True))
            .order_by(User.name)
        )
        result = await db.execute(stmt)
        students = [
            {
                "id": row.id,
                "name": row.name,
                "email": row.email,
                "roll_number": row.roll_number,
                "section_id": row.section_id,
                "status": "active",
            }
            for row in result.all()
        ]

    return students
