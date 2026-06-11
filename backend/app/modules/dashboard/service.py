import logging

from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class DashboardService:

    @staticmethod
    async def get_stats() -> dict:
        total_students = 0
        active_sessions = 0
        defaulters_count = 0
        total_attendance_sum = 0.0
        student_count = 0

        # Total students
        async for _ in db.collection("users").where(filter=FieldFilter("role", "==", "student")).stream():
            total_students += 1

        # Attendance aggregates
        async for doc in db.collection("users").where(filter=FieldFilter("role", "==", "student")).stream():
            data = doc.to_dict() or {}
            pct = data.get("attendance_percentage")
            if pct is not None:
                total_attendance_sum += float(pct)
                student_count += 1
                if float(pct) < 75.0:
                    defaulters_count += 1

        avg_attendance = round(total_attendance_sum / student_count, 1) if student_count > 0 else 0.0

        # Active sessions
        async for _ in db.collection("sessions").where(filter=FieldFilter("status", "==", "active")).stream():
            active_sessions += 1

        return {
            "total_students": total_students,
            "avg_attendance": avg_attendance,
            "active_sessions": active_sessions,
            "defaulters_count": defaulters_count,
        }
