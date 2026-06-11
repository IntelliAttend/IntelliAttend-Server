"""
Analytics API routes
"""

from fastapi import APIRouter

from app.services.analytics_service import AnalyticsService

router = APIRouter()


@router.get("/faculty/{faculty_id}/summary")
async def get_faculty_summary(faculty_id: str, days: int = 30):
    """
    Get faculty teaching summary

    Returns:
    - Total sessions conducted
    - Total students taught
    - Subjects taught
    - Faculty attendance rate
    - Average students per session
    """
    return await AnalyticsService.get_faculty_summary(faculty_id, days)


@router.get("/session/{session_id}/report")
async def get_session_report(session_id: str):
    """
    Get detailed session report

    Returns:
    - Session details
    - Attendance statistics
    - List of students with verification data
    """
    return await AnalyticsService.get_session_report(session_id)


@router.get("/subject/{subject_id}/attendance")
async def get_subject_attendance(subject_id: str, section_id: str = None, days: int = 30):
    """
    Get subject-wise attendance trends

    Returns:
    - Overall attendance percentage
    - Session-wise breakdown
    - Trends over time
    """
    return await AnalyticsService.get_subject_attendance(subject_id, section_id, days)


@router.get("/section/{section_id}/trends")
async def get_section_trends(section_id: str, days: int = 30):
    """
    Get section attendance trends

    Returns:
    - Subject-wise attendance
    - Daily trends
    - Overall statistics
    """
    return await AnalyticsService.get_section_trends(section_id, days)


@router.get("/suspicious")
async def get_suspicious_activity(days: int = 7, limit: int = 50):
    """
    Get recent suspicious attendance activity

    Returns:
    - List of suspicious records with flags
    - Summary of frequent offenders
    """
    return await AnalyticsService.get_suspicious_activity(days, limit)


@router.get("/student/{student_id}/behavior")
async def get_student_behavior(student_id: str):
    """
    Get behavioral analytics for a student
    - Consistency score
    - Delay patterns
    """
    return await AnalyticsService.get_student_consistency_score(student_id)


@router.get("/heatmap")
async def get_attendance_heatmap(days: int = 7):
    """
    Get attendance density heatmap (Day x Hour)
    """
    return await AnalyticsService.get_attendance_heatmap(days=days)


@router.get("/classroom/{classroom_id}/efficiency")
async def get_classroom_efficiency(classroom_id: str):
    """
    Get classroom utilization efficiency score
    """
    return await AnalyticsService.get_classroom_efficiency(classroom_id)


@router.get("/pulse")
async def get_pulse_metrics():
    """
    Get Layer 1 Operational Pulse
    """
    return await AnalyticsService.get_pulse_metrics()


@router.get("/intelligence/report")
async def get_intelligence_report(days: int = 7):
    """
    High-fidelity intelligence report combining all layers
    """
    return await AnalyticsService.get_intelligence_report(days)


@router.get("/course/{course_id}/performance")
async def get_course_performance(course_id: str):
    """
    Get all student performances for a specific course (used for Eligibility and Defaulters lists)
    """
    return await AnalyticsService.get_course_performance(course_id)


@router.get("/faculty/{faculty_email}/stats")
async def get_faculty_stats(faculty_email: str):
    """
    Get aggregated analytics and trends for a specific faculty
    """
    return await AnalyticsService.get_faculty_stats(faculty_email)
