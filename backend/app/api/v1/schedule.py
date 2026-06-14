"""
Schedule API routes
"""

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile
from app.services.schedule_service import ScheduleService

router = APIRouter()


@router.get("/faculty/{faculty_id}/schedule")
async def get_faculty_schedule(
    faculty_id: str,
    date: str = None,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "faculty" and current_user.id != faculty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own schedule.",
        )
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access faculty schedules.",
        )
    return await ScheduleService.get_faculty_schedule(faculty_id, date)


@router.get("/faculty/{faculty_id}/schedule/current")
async def get_current_class(
    faculty_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "faculty" and current_user.id != faculty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own schedule.",
        )
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access faculty schedules.",
        )
    current_class = await ScheduleService.get_current_class(faculty_id)

    if not current_class:
        return {"has_class": False, "message": "No classes scheduled for today"}

    return {"has_class": True, "class": current_class}
