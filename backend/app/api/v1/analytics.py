"""
Analytics API routes
"""

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.security import get_current_user, role_checker
from app.schemas.auth_schema import UserProfile
from app.services.analytics_service import AnalyticsService

router = APIRouter()


@router.get("/faculty/{faculty_id}/summary")
async def get_faculty_summary(
    faculty_id: str,
    days: int = 30,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "faculty" and current_user.id != faculty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own analytics.",
        )
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access faculty analytics.",
        )
    return await AnalyticsService.get_faculty_summary(faculty_id, days)


@router.get("/session/{session_id}/report")
async def get_session_report(
    session_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access session reports.",
        )
    return await AnalyticsService.get_session_report(session_id)


@router.get("/subject/{subject_id}/attendance")
async def get_subject_attendance(
    subject_id: str,
    section_id: str = None,
    days: int = 30,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access subject attendance analytics.",
        )
    return await AnalyticsService.get_subject_attendance(subject_id, section_id, days)


@router.get("/section/{section_id}/trends")
async def get_section_trends(
    section_id: str,
    days: int = 30,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access section trends.",
        )
    return await AnalyticsService.get_section_trends(section_id, days)


@router.get("/suspicious", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def get_suspicious_activity(days: int = 7, limit: int = 50):
    return await AnalyticsService.get_suspicious_activity(days, limit)


@router.get("/student/{student_id}/behavior")
async def get_student_behavior(
    student_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "student" and current_user.id.upper() != student_id.upper():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own behavioral analytics.",
        )
    if current_user.role not in ("faculty", "admin", "super_admin", "student"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions.",
        )
    return await AnalyticsService.get_student_consistency_score(student_id)


@router.get("/heatmap", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def get_attendance_heatmap(days: int = 7):
    return await AnalyticsService.get_attendance_heatmap(days=days)


@router.get("/classroom/{classroom_id}/efficiency")
async def get_classroom_efficiency(
    classroom_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access classroom analytics.",
        )
    return await AnalyticsService.get_classroom_efficiency(classroom_id)


@router.get("/pulse", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def get_pulse_metrics():
    return await AnalyticsService.get_pulse_metrics()


@router.get("/intelligence/report", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def get_intelligence_report(days: int = 7):
    return await AnalyticsService.get_intelligence_report(days)


@router.get("/course/{course_id}/performance")
async def get_course_performance(
    course_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access course performance analytics.",
        )
    return await AnalyticsService.get_course_performance(course_id)


@router.get("/faculty/{faculty_email}/stats")
async def get_faculty_stats(
    faculty_email: str,
    current_user: UserProfile = Depends(get_current_user),
):
    if current_user.role == "faculty" and current_user.email != faculty_email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own stats.",
        )
    if current_user.role == "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Students cannot access faculty stats.",
        )
    return await AnalyticsService.get_faculty_stats(faculty_email)
