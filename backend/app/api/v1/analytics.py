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
    """
    Get faculty teaching summary

    Returns:
    - Total sessions conducted
    - Total students taught
    - Subjects taught
    - Faculty attendance rate
    - Average students per session
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    if current_user.role in ("faculty", "hod") and current_user.id != faculty_id and current_user.email != faculty_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only view your own analytics.")
    return await AnalyticsService.get_faculty_summary(faculty_id, days)


@router.get("/session/{session_id}/report")
async def get_session_report(
    session_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get detailed session report

    Returns:
    - Session details
    - Attendance statistics
    - List of students with verification data
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_session_report(session_id)


@router.get("/subject/{subject_id}/attendance")
async def get_subject_attendance(
    subject_id: str,
    section_id: str = None,
    days: int = 30,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get subject-wise attendance trends

    Returns:
    - Overall attendance percentage
    - Session-wise breakdown
    - Trends over time
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_subject_attendance(subject_id, section_id, days)


@router.get("/section/{section_id}/trends")
async def get_section_trends(
    section_id: str,
    days: int = 30,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get section attendance trends

    Returns:
    - Subject-wise attendance
    - Daily trends
    - Overall statistics
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_section_trends(section_id, days)


@router.get("/suspicious")
async def get_suspicious_activity(
    days: int = 7,
    limit: int = 50,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get recent suspicious attendance activity

    Returns:
    - List of suspicious records with flags
    - Summary of frequent offenders
    """
    if current_user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return await AnalyticsService.get_suspicious_activity(days, limit)


@router.get("/student/{student_id}/behavior")
async def get_student_behavior(
    student_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get behavioral analytics for a student
    - Consistency score
    - Delay patterns
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_student_consistency_score(student_id)


@router.get("/heatmap")
async def get_attendance_heatmap(
    days: int = 7,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get attendance density heatmap (Day x Hour)
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_attendance_heatmap(days=days)


@router.get("/classroom/{classroom_id}/efficiency")
async def get_classroom_efficiency(
    classroom_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get classroom utilization efficiency score
    """
    if current_user.role not in ("admin", "super_admin", "infrastructure_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_classroom_efficiency(classroom_id)


@router.get("/pulse")
async def get_pulse_metrics(
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get Layer 1 Operational Pulse
    """
    if current_user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return await AnalyticsService.get_pulse_metrics()


@router.get("/intelligence/report")
async def get_intelligence_report(
    days: int = 7,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    High-fidelity intelligence report combining all layers
    """
    if current_user.role not in ("admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    return await AnalyticsService.get_intelligence_report(days)


@router.get("/course/{course_id}/performance")
async def get_course_performance(
    course_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get all student performances for a specific course (used for Eligibility and Defaulters lists)
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return await AnalyticsService.get_course_performance(course_id)


@router.get("/faculty/{faculty_email}/stats")
async def get_faculty_stats(
    faculty_email: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get aggregated analytics and trends for a specific faculty
    """
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    if current_user.role in ("faculty", "hod") and current_user.email != faculty_email and current_user.id != faculty_email:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only view your own stats.")
    return await AnalyticsService.get_faculty_stats(faculty_email)
