"""
Nightly Compilation Script — Automated Daily Maintenance Job

This script is designed to be run as a cron job or via Google Cloud Scheduler
at 12:00 AM daily. It performs:

1. Attendance Percentage Compilation (Push Model) — Task 5
2. 75% Threshold Auto-Flagging — Task 6
3. Security Audit Summary Generation — Task 7
4. Expired Pending Scans Cleanup — Task 1 (maintenance)

Usage:
    python -m scripts.maintenance.nightly_compilation

    Or via crontab:
    0 0 * * * cd /path/to/backend && /path/to/venv/bin/python -m scripts.maintenance.nightly_compilation
"""

import asyncio
import logging
import os
import sys
from datetime import UTC, datetime, timedelta

# Ensure the backend app is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("nightly_compilation")


async def compile_attendance_percentages():
    """
    Task 5: Calculate subject-wise and overall attendance percentages
    for all active students and push results to their Firestore profiles.
    """
    from app.core.firebase import FieldFilter, db

    logger.info("=== Starting Attendance Percentage Compilation ===")

    students_ref = db.collection("students")
    attendance_ref = db.collection("student_attendance")
    sessions_ref = db.collection("sessions")

    compiled_count = 0

    async for student_doc in students_ref.stream():
        student_id = student_doc.id
        student_data = student_doc.to_dict()

        if student_data.get("account_status") == "DEACTIVATED":
            continue

        section_id = student_data.get("section_id")
        if not section_id:
            continue

        try:
            # Get all sessions for this student's section
            section_sessions = []
            async for sess_doc in sessions_ref.where(
                filter=FieldFilter("section_id", "==", section_id)
            ).where(filter=FieldFilter("status", "==", "ended")).stream():
                sess_data = sess_doc.to_dict()
                sess_data["id"] = sess_doc.id
                section_sessions.append(sess_data)

            if not section_sessions:
                continue

            # Get all attendance records for this student
            student_attendance = []
            async for att_doc in attendance_ref.where(
                filter=FieldFilter("student_id", "==", student_id)
            ).stream():
                att_data = att_doc.to_dict()
                student_attendance.append(att_data)

            # Build subject-wise summary
            subject_summary = {}
            for session in section_sessions:
                subject_id = session.get("subject_id", "unknown")
                if subject_id not in subject_summary:
                    subject_summary[subject_id] = {"total": 0, "attended": 0}
                subject_summary[subject_id]["total"] += 1

                # Check if student attended this session
                attended = any(
                    att.get("session_id") == session["id"]
                    and att.get("status") in ("present", "suspicious")
                    for att in student_attendance
                )
                if attended:
                    subject_summary[subject_id]["attended"] += 1

            # Calculate percentages
            for subject_id, stats in subject_summary.items():
                if stats["total"] > 0:
                    stats["percentage"] = round(
                        (stats["attended"] / stats["total"]) * 100, 2
                    )
                else:
                    stats["percentage"] = 0.0

            # Overall percentage
            total_sessions = sum(s["total"] for s in subject_summary.values())
            total_attended = sum(s["attended"] for s in subject_summary.values())
            overall_percentage = (
                round((total_attended / total_sessions) * 100, 2)
                if total_sessions > 0
                else 0.0
            )

            # Push to student profile
            await students_ref.document(student_id).update(
                {
                    "attendance_summary": {
                        "subjects": subject_summary,
                        "overall_percentage": overall_percentage,
                        "total_sessions": total_sessions,
                        "total_attended": total_attended,
                        "last_compiled": datetime.now(UTC).isoformat(),
                    }
                }
            )

            compiled_count += 1

        except Exception as e:
            logger.error(
                "Failed to compile attendance for student %s: %s", student_id, e
            )
            continue

    logger.info("Compiled attendance for %d students", compiled_count)
    return compiled_count


async def flag_low_attendance(threshold: float = 75.0):
    """
    Task 6: Auto-flag students below the 75% attendance threshold.
    Generates a daily shortage report.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db

    logger.info("=== Starting Threshold Auto-Flagging (%.1f%%) ===", threshold)

    students_ref = db.collection("students")
    flagged_students = []

    async for student_doc in students_ref.stream():
        student_data = student_doc.to_dict()
        student_id = student_doc.id
        summary = student_data.get("attendance_summary", {})
        overall = summary.get("overall_percentage", 100.0)

        if overall < threshold and summary.get("total_sessions", 0) > 0:
            # Flag the student
            await students_ref.document(student_id).update(
                {
                    "low_attendance_flag": True,
                    "flagged_date": datetime.now(UTC).isoformat(),
                    "flagged_percentage": overall,
                }
            )
            flagged_students.append(
                {
                    "student_id": student_id,
                    "name": student_data.get("name", "Unknown"),
                    "section_id": student_data.get("section_id"),
                    "overall_percentage": overall,
                }
            )
        elif overall >= threshold:
            # Clear flag if attendance has recovered
            if student_data.get("low_attendance_flag"):
                await students_ref.document(student_id).update(
                    {"low_attendance_flag": False}
                )

    # Generate daily shortage report
    if flagged_students:
        report_date = datetime.now(UTC).strftime("%Y-%m-%d")
        report_ref = db.collection("reports").document(f"shortage_{report_date}")
        await report_ref.set(
            {
                "type": "daily_shortage",
                "date": report_date,
                "threshold": threshold,
                "total_flagged": len(flagged_students),
                "students": flagged_students,
                "generated_at": SERVER_TIMESTAMP,
            }
        )
        logger.info(
            "Shortage report generated: %d students below %.1f%%",
            len(flagged_students),
            threshold,
        )

    return len(flagged_students)


async def generate_security_audit_summary(violation_threshold: int = 50):
    """
    Task 7: Aggregate security violations from the past 24 hours
    and generate admin alerts if threshold is exceeded.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db

    logger.info("=== Starting Security Audit Summary ===")

    cutoff = datetime.now(UTC) - timedelta(hours=24)
    audit_ref = db.collection("security_audit_log")

    # Count violations in the past 24 hours
    violation_count = 0
    violation_types = {}

    async for doc in audit_ref.stream():
        data = doc.to_dict()
        event_time = data.get("timestamp") or data.get("created_at")

        if event_time and hasattr(event_time, "timestamp"):
            if event_time.timestamp() >= cutoff.timestamp():
                violation_count += 1
                vtype = data.get("event_type", "unknown")
                violation_types[vtype] = violation_types.get(vtype, 0) + 1

    logger.info("Found %d security violations in the past 24 hours", violation_count)

    # Generate alert if threshold exceeded
    if violation_count >= violation_threshold:
        alert_date = datetime.now(UTC).strftime("%Y-%m-%d")
        alert_ref = db.collection("admin_alerts").document(
            f"security_{alert_date}"
        )
        await alert_ref.set(
            {
                "type": "security_violation_alert",
                "date": alert_date,
                "total_violations": violation_count,
                "violation_breakdown": violation_types,
                "threshold": violation_threshold,
                "severity": "CRITICAL"
                if violation_count >= violation_threshold * 2
                else "WARNING",
                "generated_at": SERVER_TIMESTAMP,
            }
        )
        logger.warning(
            "ALERT: %d violations exceed threshold of %d — admin alert created",
            violation_count,
            violation_threshold,
        )

    return violation_count


async def cleanup_expired_pending_scans():
    """
    Task 1 (maintenance): Clean up expired orphaned scans from the buffer.
    """
    from app.services.pending_scans_service import PendingScansService

    logger.info("=== Cleaning Up Expired Pending Scans ===")
    service = PendingScansService()
    deleted = await service.cleanup_expired()
    logger.info("Deleted %d expired pending scans", deleted)
    return deleted


async def main():
    """Run all nightly compilation tasks."""
    logger.info("=" * 60)
    logger.info("NIGHTLY COMPILATION JOB STARTED AT %s", datetime.now(UTC).isoformat())
    logger.info("=" * 60)

    results = {}

    try:
        results["attendance_compiled"] = await compile_attendance_percentages()
    except Exception as e:
        logger.error("Attendance compilation failed: %s", e)
        results["attendance_compiled"] = f"ERROR: {e}"

    try:
        results["students_flagged"] = await flag_low_attendance()
    except Exception as e:
        logger.error("Threshold flagging failed: %s", e)
        results["students_flagged"] = f"ERROR: {e}"

    try:
        results["security_violations"] = await generate_security_audit_summary()
    except Exception as e:
        logger.error("Security audit summary failed: %s", e)
        results["security_violations"] = f"ERROR: {e}"

    try:
        results["expired_scans_cleaned"] = await cleanup_expired_pending_scans()
    except Exception as e:
        logger.error("Pending scans cleanup failed: %s", e)
        results["expired_scans_cleaned"] = f"ERROR: {e}"

    logger.info("=" * 60)
    logger.info("NIGHTLY JOB COMPLETE. Results: %s", results)
    logger.info("=" * 60)

    return results


if __name__ == "__main__":
    asyncio.run(main())
