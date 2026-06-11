"""
Analytics Service - Generate attendance reports and statistics
"""

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import firebase_admin
import numpy as np
from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.core import firebase

logger = logging.getLogger(__name__)


class AnalyticsService:
    """Handle analytics and reporting"""

    @staticmethod
    def _json_default(obj):
        """Serialize datetime, numpy types for Redis caching."""
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        raise TypeError(f"Type {type(obj)} not serializable")

    @staticmethod
    async def _cache_get(cache_key: str) -> dict | None:
        """Fetch cached analytics result from Redis."""
        try:
            from app.core.redis import redis_client
            if redis_client:
                cached = await redis_client.get(cache_key)
                if cached:
                    return json.loads(cached)
        except Exception as e:
            logger.debug("Analytics cache GET failed for %s: %s", cache_key, e)
        return None

    @staticmethod
    async def _cache_set(cache_key: str, data: dict, ttl: int) -> None:
        """Store analytics result in Redis with TTL."""
        try:
            from app.core.redis import redis_client
            if redis_client:
                await redis_client.set(
                    cache_key,
                    json.dumps(data, default=AnalyticsService._json_default),
                    ex=ttl,
                )
        except Exception as e:
            logger.debug("Analytics cache SET failed for %s: %s", cache_key, e)

    @staticmethod
    def _get_db():
        """Get Firestore client"""
        if not firebase_admin._apps:
            firebase.initialize_firebase()
        return firestore.client()

    @staticmethod
    async def get_faculty_summary(faculty_id: str, days: int = 30):
        """
        Get faculty teaching summary
        Cached in Redis for 300s.
        """
        cache_key = f"analytics:faculty_summary:{faculty_id}:{days}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()

        cutoff_date = datetime.now() - timedelta(days=days)

        sessions = (
            db.collection("sessions")
            .where(filter=FieldFilter("faculty_id", "==", faculty_id))
            .where(filter=FieldFilter("created_at", ">=", cutoff_date))
            .stream()
        )

        total_sessions = 0
        total_students_present = 0
        subjects = set()

        for session_doc in sessions:
            total_sessions += 1
            session_data = session_doc.to_dict()
            subjects.add(session_data.get("subject_id"))

            attendance_query = (
                db.collection("student_attendance")
                .where(filter=FieldFilter("session_id", "==", session_doc.id))
                .where(filter=FieldFilter("status", "==", "present"))
                .count()
            )
            count_res = await attendance_query.get()
            total_students_present += count_res[0].value

        faculty_attendance_query = (
            db.collection("faculty_attendance")
            .where(filter=FieldFilter("faculty_id", "==", faculty_id))
            .where(filter=FieldFilter("timestamp", ">=", cutoff_date))
            .count()
        )
        fac_count_res = await faculty_attendance_query.get()
        faculty_present_count = fac_count_res[0].value

        result = {
            "faculty_id": faculty_id,
            "period_days": days,
            "total_sessions": total_sessions,
            "total_students_taught": total_students_present,
            "unique_subjects": len(subjects),
            "faculty_attendance_rate": round(
                (faculty_present_count / total_sessions * 100) if total_sessions > 0 else 0, 2
            ),
            "avg_students_per_session": (
                round(total_students_present / total_sessions, 2) if total_sessions > 0 else 0
            ),
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=300)
        return result

    @staticmethod
    async def get_session_report(session_id: str):
        """
        Get detailed report for a specific session

        Args:
            session_id: Session ID

        Returns:
            Session report with attendance details
        """
        db = AnalyticsService._get_db()

        # Get session
        session_ref = db.collection("sessions").document(session_id)
        session_doc = await session_ref.get()

        if not session_doc.exists:
            return {"error": "Session not found"}

        session_data = session_doc.to_dict()

        # Get all attendance records
        attendance_records = (
            db.collection("student_attendance").where(filter=FieldFilter("session_id", "==", session_id)).stream()
        )

        present_count = 0
        suspicious_count = 0
        students = []

        for att_doc in attendance_records:
            att_data = att_doc.to_dict()

            if att_data.get("status") == "present":
                present_count += 1
            elif att_data.get("status") == "suspicious":
                suspicious_count += 1

            students.append(
                {
                    "student_id": att_data.get("student_id"),
                    "status": att_data.get("status"),
                    "timestamp": att_data.get("timestamp"),
                    "verification": att_data.get("verification_data", {}),
                }
            )

        # Get expected student count from section
        expected_count = 0
        if session_data.get("section_id"):
            section_ref = db.collection("sections").document(session_data["section_id"])
            section_doc = await section_ref.get()
            if section_doc.exists:
                expected_count = section_doc.to_dict().get("total_students", 0)

        attendance_percentage = round(
            (present_count / expected_count * 100) if expected_count > 0 else 0, 2
        )

        return {
            "session_id": session_id,
            "subject_id": session_data.get("subject_id"),
            "section_id": session_data.get("section_id"),
            "faculty_id": session_data.get("faculty_id"),
            "classroom_id": session_data.get("classroom_id"),
            "created_at": session_data.get("created_at"),
            "status": session_data.get("status"),
            "statistics": {
                "expected_students": expected_count,
                "present": present_count,
                "absent": expected_count - present_count,
                "suspicious": suspicious_count,
                "attendance_percentage": attendance_percentage,
            },
            "students": students,
        }

    @staticmethod
    async def get_subject_attendance(subject_id: str, section_id: str = None, days: int = 30):
        """
        Get attendance trends for a subject
        Cached in Redis for 300s.
        """
        cache_key = f"analytics:subject_attendance:{subject_id}:{section_id or 'all'}:{days}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()

        cutoff_date = datetime.now() - timedelta(days=days)

        query = (
            db.collection("sessions")
            .where(filter=FieldFilter("subject_id", "==", subject_id))
            .where(filter=FieldFilter("created_at", ">=", cutoff_date))
        )

        if section_id:
            query = query.where(filter=FieldFilter("section_id", "==", section_id))

        sessions = query.stream()

        session_stats = []
        total_present = 0
        total_expected = 0

        for session_doc in sessions:
            session_data = session_doc.to_dict()

            present_query = (
                db.collection("student_attendance")
                .where(filter=FieldFilter("session_id", "==", session_doc.id))
                .where(filter=FieldFilter("status", "==", "present"))
                .count()
            )
            present_res = await present_query.get()
            present_count = present_res[0].value

            expected = 0
            if session_data.get("section_id"):
                section_ref = db.collection("sections").document(session_data["section_id"])
                section_doc = await section_ref.get()
                if section_doc.exists:
                    expected = section_doc.to_dict().get("total_students", 0)

            total_present += present_count
            total_expected += expected

            session_stats.append(
                {
                    "session_id": session_doc.id,
                    "date": session_data.get("created_at"),
                    "present": present_count,
                    "expected": expected,
                    "percentage": round((present_count / expected * 100) if expected > 0 else 0, 2),
                }
            )

        overall_percentage = round(
            (total_present / total_expected * 100) if total_expected > 0 else 0, 2
        )

        result = {
            "subject_id": subject_id,
            "section_id": section_id,
            "period_days": days,
            "total_sessions": len(session_stats),
            "overall_attendance": overall_percentage,
            "sessions": session_stats,
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=300)
        return result

    @staticmethod
    async def get_section_trends(section_id: str, days: int = 30):
        """
        Get attendance trends for a section
        Cached in Redis for 300s.
        """
        cache_key = f"analytics:section_trends:{section_id}:{days}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()

        cutoff_date = datetime.now() - timedelta(days=days)

        section_ref = db.collection("sections").document(section_id)
        section_doc = await section_ref.get()

        if not section_doc.exists:
            return {"error": "Section not found"}

        section_data = section_doc.to_dict()
        total_students = section_data.get("total_students", 0)

        sessions = (
            db.collection("sessions")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .where(filter=FieldFilter("created_at", ">=", cutoff_date))
            .stream()
        )

        subject_wise = defaultdict(lambda: {"sessions": 0, "total_present": 0})
        daily_attendance = []

        for session_doc in sessions:
            session_data = session_doc.to_dict()
            subject_id = session_data.get("subject_id")

            present_query = (
                db.collection("student_attendance")
                .where(filter=FieldFilter("session_id", "==", session_doc.id))
                .where(filter=FieldFilter("status", "==", "present"))
                .count()
            )
            present_res = await present_query.get()
            present_count = present_res[0].value

            subject_wise[subject_id]["sessions"] += 1
            subject_wise[subject_id]["total_present"] += present_count

            daily_attendance.append(
                {
                    "date": session_data.get("created_at"),
                    "subject_id": subject_id,
                    "present": present_count,
                    "percentage": round(
                        (present_count / total_students * 100) if total_students > 0 else 0, 2
                    ),
                }
            )

        subject_stats = []
        for subject_id, stats in subject_wise.items():
            expected_total = stats["sessions"] * total_students
            percentage = round(
                (stats["total_present"] / expected_total * 100) if expected_total > 0 else 0, 2
            )

            subject_stats.append(
                {
                    "subject_id": subject_id,
                    "sessions": stats["sessions"],
                    "average_attendance": percentage,
                }
            )

        result = {
            "section_id": section_id,
            "total_students": total_students,
            "period_days": days,
            "subject_wise": subject_stats,
            "daily_trends": sorted(daily_attendance, key=lambda x: x["date"], reverse=True),
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=300)
        return result

    @staticmethod
    async def get_suspicious_activity(days: int = 7, limit: int = 50):
        """
        Get recent suspicious attendance activity
        Cached in Redis for 300s.
        """
        cache_key = f"analytics:suspicious_activity:{days}:{limit}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()
        cutoff_date = datetime.now() - timedelta(days=days)

        query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("status", "==", "suspicious"))
            .where(filter=FieldFilter("marked_at", ">=", cutoff_date))
            .order_by("marked_at", direction="DESCENDING")
            .limit(limit)
        )

        suspicious_records = []
        offender_counts = defaultdict(int)

        async for doc in query.stream():
            data = doc.to_dict()
            student_id = data.get("student_id")
            offender_counts[student_id] += 1

            suspicious_records.append(
                {
                    "id": doc.id,
                    "student_id": student_id,
                    "session_id": data.get("session_id"),
                    "status": data.get("status"),
                    "trust_score": data.get("trust_score"),
                    "flags": data.get("trust_flags", []),
                    "marked_at": data.get("marked_at"),
                }
            )

        top_offenders = sorted(
            [{"student_id": k, "count": v} for k, v in offender_counts.items()],
            key=lambda x: x["count"],
            reverse=True,
        )[:10]

        result = {
            "period_days": days,
            "total_suspicious": len(suspicious_records),
            "top_offenders": top_offenders,
            "records": suspicious_records,
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=300)
        return result

    @staticmethod
    async def get_student_consistency_score(student_id: str):
        """
        Calculate Attendance Consistency Score:
        Consistency = 1 - (σ of daily attendance times / µ of class start times)
        """
        db = AnalyticsService._get_db()

        # Get last 30 attendance records
        records = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("student_id", "==", student_id))
            .where(filter=FieldFilter("status", "==", "present"))
            .order_by("marked_at", direction="DESCENDING")
            .limit(30)
            .stream()
        )

        # Collect all attendance records to batch-fetch sessions (P1 — eliminates N+1)
        attendance_records: list[dict[str, Any]] = []
        async for doc in records:
            data = doc.to_dict()
            attendance_records.append(data)

        # Batch-fetch all referenced sessions in a single query
        session_ids = list({r.get("session_id") for r in attendance_records if r.get("session_id")})
        session_start_times: dict[str, Any] = {}
        if session_ids:
            from google.cloud.firestore import FieldFilter
            sessions_query = db.collection("sessions").where(
                filter=FieldFilter("__name__", "in", session_ids)
            )
            async for doc in sessions_query.stream():
                session_start_times[doc.id] = doc.to_dict().get("scheduled_at")

        timedeltas = []
        for data in attendance_records:
            session_id = data.get("session_id")
            marked_at = data.get("marked_at")
            session_start = session_start_times.get(session_id)
            if session_start and marked_at:
                diff = abs((marked_at - session_start).total_seconds() / 60.0)
                timedeltas.append(diff)

        if not timedeltas or len(timedeltas) < 3:
            return {"student_id": student_id, "consistency_score": 1.0, "insufficient_data": True}

        mean_diff = float(np.mean(timedeltas))
        std_dev = float(np.std(timedeltas))

        # Normalized score (0 to 1)
        # Higher variation = lower consistency
        consistency = max(0.0, 1.0 - (std_dev / (mean_diff + 1e-6)))

        return {
            "student_id": student_id,
            "consistency_score": round(float(consistency), 2),
            "avg_delay_minutes": round(float(mean_diff), 2),
            "std_dev_minutes": round(float(std_dev), 2),
            "samples": len(timedeltas),
        }

    @staticmethod
    async def get_attendance_heatmap(department_id: str = None, days: int = 7):
        """
        Generate Attendance Submission Rate Matrix (Heatmap)
        Cached in Redis for 300s. Heatmap data changes slowly.
        """
        cache_key = f"analytics:heatmap:{department_id or 'all'}:{days}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()
        cutoff_date = datetime.now() - timedelta(days=days)

        query = db.collection("student_attendance").where(filter=FieldFilter("marked_at", ">=", cutoff_date))
        records = query.stream()

        # Matrix: Day (0-6) x Hour (0-23)
        matrix = np.zeros((7, 24))

        for doc in records:
            data = doc.to_dict()
            dt = data.get("marked_at")
            if dt:
                day = dt.weekday()
                hour = dt.hour
                matrix[day][hour] = matrix[day][hour] + 1

        days_labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        result = {}

        for i, day_name in enumerate(days_labels):
            result[day_name] = matrix[i].tolist()

        result_data = {"period_days": days, "heatmap": result, "total_samples": int(np.sum(matrix))}
        await AnalyticsService._cache_set(cache_key, result_data, ttl=300)
        return result_data

    @staticmethod
    async def get_classroom_efficiency(classroom_id: str):
        """
        Room Efficiency Score = (Actual_attendance / Room_capacity) * (Session_duration / Scheduled_duration)
        """
        db = AnalyticsService._get_db()

        room_doc = await db.collection("classrooms").document(classroom_id).get()
        if not room_doc.exists:
            return {"error": "Classroom not found"}

        capacity = room_doc.to_dict().get("capacity", 1)

        # Get last 10 sessions in this room
        sessions = (
            db.collection("sessions")
            .where(filter=FieldFilter("classroom_id", "==", classroom_id))
            .order_by("created_at", direction="DESCENDING")
            .limit(10)
            .stream()
        )

        efficiency_scores = []
        for sess_doc in sessions:
            sess_data = sess_doc.to_dict()

            # Count attendance
            attendance_count = (
                await db.collection("student_attendance")
                .where(filter=FieldFilter("session_id", "==", sess_doc.id))
                .count()
                .get()
            )
            present = attendance_count[0][0].value

            utilization = present / capacity if capacity > 0 else 0

            # Duration factor (assumed 1.0 for now unless we have actual vs scheduled)
            duration_factor = 1.0

            efficiency_scores.append(utilization * duration_factor)

        avg_efficiency = float(np.mean(efficiency_scores)) if efficiency_scores else 0.0

        return {
            "classroom_id": classroom_id,
            "room_name": room_doc.to_dict().get("name"),
            "capacity": capacity,
            "avg_efficiency_score": round(float(avg_efficiency), 2),
            "recent_sessions": len(efficiency_scores),
        }

    @staticmethod
    async def get_pulse_metrics():
        """
        Layer 1 Operational Pulse - Actual live metrics
        Cached in Redis for 60s to avoid repeated collection scans.
        """
        cache_key = "analytics:pulse_metrics"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()
        cutoff_1h = datetime.now() - timedelta(hours=1)

        # 1. Active Sessions
        active_sessions_count = 0
        active_query = db.collection("ActiveSessions").where(filter=FieldFilter("status", "==", "active")).count().get()
        active_sessions_count = active_query[0][0].value

        # 2. RPS (proxy using last hour attendance)
        attendance_1h = (
            db.collection("student_attendance").where(filter=FieldFilter("marked_at", ">=", cutoff_1h)).count().get()
        )
        requests_1h = attendance_1h[0][0].value
        rps = requests_1h / 3600.0

        # 3. Avg Trust (rolling 100)
        recent_trust = (
            db.collection("student_attendance")
            .order_by("marked_at", direction="DESCENDING")
            .limit(100)
            .stream()
        )
        trust_scores = []
        async for doc in recent_trust:
            trust_scores.append(doc.to_dict().get("trust_score", 0.0))

        avg_trust = float(np.mean(trust_scores)) if trust_scores else 0.0

        # 4. Error Rate (Last 100 validation failures)
        failures_count = 0
        failures_query = (
            db.collection("ValidationFailures").where(filter=FieldFilter("logged_at", ">=", cutoff_1h)).count().get()
        )
        failures_count = failures_query[0][0].value

        # Total interactions = successes + failures
        total_interactions = requests_1h + failures_count
        error_rate = (failures_count / total_interactions * 100) if total_interactions > 0 else 0.0

        result = {
            "active_sessions": int(active_sessions_count),
            "requests_per_second": round(float(rps), 4),
            "avg_trust_score": round(float(avg_trust), 2),
            "error_rate_percentage": round(float(error_rate), 2),
            "timestamp": datetime.now().isoformat(),
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=60)
        return result

    @staticmethod
    async def get_intelligence_report(days: int = 7):
        """
        Unified Intelligence Feed for the Admin Portal
        Cached in Redis for 300s. Results are bucketed hourly and change slowly.
        """
        cache_key = f"analytics:intelligence_report:{days}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()

        # 1. Pulse (Real-time)
        pulse = await AnalyticsService.get_pulse_metrics()

        # 2. Main Trend (Layer 2)
        # Fetch last 24 hours of attendance buckets
        cutoff = datetime.now() - timedelta(days=1)
        attendance_stream = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("marked_at", ">=", cutoff))
            .order_by("marked_at")
            .stream()
        )

        hourly_hits = [0] * 24
        trust_hits = [0] * 24

        async for doc in attendance_stream:
            data = doc.to_dict()
            hour = data["marked_at"].hour
            hourly_hits[hour] += 1
            if data.get("trust_score", 0) > 0.8:
                trust_hits[hour] += 1

        # 3. Enhanced Anomalies with "Faces" (identicons/avatars)
        suspicious_records = []
        suspicious_stream = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("trust_score", "<", 0.7))
            .order_by("marked_at", direction="DESCENDING")
            .limit(10)
            .stream()
        )

        async for doc in suspicious_stream:
            data = doc.to_dict()
            student_id = data.get("student_id")

            # Hydrate student name/avatar
            student_doc = await db.collection("students").document(student_id).get()
            student_info = student_doc.to_dict() if student_doc.exists else {}

            suspicious_records.append(
                {
                    "id": doc.id,
                    "student_id": student_id,
                    "name": student_info.get("full_name", f"Student {student_id[:4]}"),
                    "avatar": student_info.get("profile_pic")
                    or f"https://api.dicebear.com/7.x/identicon/svg?seed={student_id}",
                    "trust_score": data.get("trust_score", 0.0),
                    "flags": data.get("flags", []),
                    "marked_at": data.get("marked_at"),
                    "location": data.get("location_metadata", {}).get("room_name", "Unknown Area"),
                }
            )

        # 4. Heatmap (Layer 2)
        heatmap_res = await AnalyticsService.get_attendance_heatmap(days=days)

        result = {
            "summary": pulse,
            "trends": {
                "labels": [f"{h:02d}:00" for h in range(24)],
                "volume": hourly_hits,
                "trust_passes": trust_hits,
            },
            "anomalies": suspicious_records,
            "heatmap": heatmap_res.get("heatmap", {}),
            "generated_at": datetime.now().isoformat(),
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=300)
        return result

    @staticmethod
    async def get_course_performance(course_id: str):
        """
        Get all student performances for a specific course.
        Queries the 'course_performance' collection.
        Cached in Redis for 300s.
        """
        cache_key = f"analytics:course_performance:{course_id}"
        cached = await AnalyticsService._cache_get(cache_key)
        if cached:
            return cached

        db = AnalyticsService._get_db()

        records_stream = (
            db.collection("course_performance").where(filter=FieldFilter("course_id", "==", course_id)).stream()
        )

        students = []
        async for doc in records_stream:
            data = doc.to_dict()
            students.append(
                {
                    "student_id": data.get("student_id"),
                    "student_name": data.get("student_name", "Unknown"),
                    "attended_count": data.get("attended_count", 0),
                    "total_classes": data.get("total_classes", 0),
                    "percentage": data.get("percentage", 0.0),
                }
            )

        total_students = len(students)
        avg_percentage = float(np.mean([s["percentage"] for s in students])) * 100 if students else 0.0

        result = {
            "course_id": course_id,
            "total_students": total_students,
            "average_percentage": round(avg_percentage, 2),
            "students": students,
        }
        await AnalyticsService._cache_set(cache_key, result, ttl=300)
        return result

    @staticmethod
    async def get_faculty_stats(faculty_email: str):
        """
        Get aggregated analytics and trends for a specific faculty.
        Queries the 'faculty_stats' pre-calculated collection.
        This powers the Analytics Hub in the mobile app.
        """
        db = AnalyticsService._get_db()

        doc_ref = db.collection("faculty_stats").document(faculty_email)
        doc = await doc_ref.get()

        if not doc.exists:
            # Return empty/default structure if not found
            return {
                "faculty_email": faculty_email,
                "department_average": 0.0,
                "total_expected_strength": 0,
                "live_present_count": 0,
                "attendance_trend": [],
                "section_performance": [],
                "message": "Stats not yet calculated for this faculty",
            }

        return doc.to_dict()
