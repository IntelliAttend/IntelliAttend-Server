"""
Report Generation Service — Horizon Aggregator, Offline Sync Integrity Channel,
and Chrono-Behavioral Pattern Evaluator.

Pipeline:
  1. Resolve the student's subjects from their section timetable.
  2. For each subject, query the sessions collection and the student_attendance
     collection to compute S_total and S_present.
  3. Horizon Aggregator: bunk buffer (how many future skips before ratio < 75%)
     and recovery streak (how many consecutive attends needed to restore ≥ 75%).
  4. Offline Sync Channel: separate PRESENT from PENDING_AUDIT records for the
     student's mobile dashboard sync-progress log.
  5. Chrono-Behavioral Evaluator: cluster absences by day-of-week × time-slot;
     inject behavioral_insights when anomaly thresholds are breached.
"""

import logging
import time
from collections import defaultdict

from app.core.firebase import db

logger = logging.getLogger(__name__)

ACCEPT_THRESHOLD = 0.75  # 75 % attendance floor
CONSECUTIVE_ABSENCE_WARNING = 3  # warn if ≥ 3 consecutive morning sessions absent


class ReportGenerationService:

    @staticmethod
    async def generate_report(student_id: str) -> dict:
        """Generate the full attendance report for a student.

        Returns a dict matching the ReportResponse schema.
        """
        now_ms = int(time.time() * 1000)

        # 1. Resolve student section & subjects
        section_id, subjects_map = await _resolve_student_subjects(student_id)

        if not subjects_map:
            logger.info("No subjects found for student %s — returning empty report", student_id)
            return {
                "student_id": student_id,
                "generated_at_ms": now_ms,
                "horizon": {"subjects": []},
                "offline_sync": {"present_count": 0, "pending_audit_count": 0, "records": []},
                "behavioral": {"absent_by_slot": [], "absentee_rate": 0.0, "behavioral_insights": []},
            }

        # 2. Fetch ALL sessions for the student's section
        all_sessions = await _fetch_section_sessions(section_id)
        session_subject_map = {s["session_id"]: s for s in all_sessions}

        # 3. Fetch the student's attendance records
        attendance_map = await _fetch_student_attendance(student_id, list(session_subject_map.keys()))

        # ── Horizon Aggregator ────────────────────────────────────────────
        subject_horizons = []
        total_present = 0
        total_planned = len(all_sessions)

        for subject_id, subj_info in subjects_map.items():
            subject_sessions = [s for s in all_sessions if s.get("subject_id") == subject_id]
            s_total = len(subject_sessions)
            s_present = sum(
                1 for s in subject_sessions
                if attendance_map.get(s["session_id"], {}).get("status") == "present"
            )
            s_absent = s_total - s_present
            ratio = s_present / s_total if s_total > 0 else 0.0

            # Bunk buffer: max x such that S_present / (S_total + x) >= 0.75
            if s_total > 0 and ratio >= ACCEPT_THRESHOLD:
                bunk_raw = s_present / ACCEPT_THRESHOLD - s_total
                bunk_buffer = max(0, int(bunk_raw))
            else:
                bunk_buffer = 0

            # Recovery streak: min y such that (S_present + y) / (S_total + y) >= 0.75
            if ratio < ACCEPT_THRESHOLD and s_total > 0:
                recovery_needed = int(3 * s_total - 4 * s_present)
                recovery_streak = max(0, recovery_needed)
            else:
                recovery_streak = None

            total_present += s_present

            subject_horizons.append({
                "subject_id": subject_id,
                "subject_name": subj_info.get("name", ""),
                "total_sessions": s_total,
                "present_count": s_present,
                "absent_count": s_absent,
                "attendance_ratio": round(ratio, 4),
                "bunk_buffer": bunk_buffer,
                "recovery_streak": recovery_streak,
            })

        # ── Offline Sync Integrity Channel ────────────────────────────────
        sync_records = []
        present_count = 0
        pending_audit_count = 0

        for session_id, att in attendance_map.items():
            status = att.get("status", "present")
            session_info = session_subject_map.get(session_id, {})
            subj_info = subjects_map.get(session_info.get("subject_id", ""), {})

            sync_records.append({
                "session_id": session_id,
                "status": status,
                "subject_id": session_info.get("subject_id", ""),
                "subject_name": subj_info.get("name", ""),
                "recorded_at_ms": att.get("recorded_at_ms", 0),
                "trust_score": att.get("trust_score", 0),
            })

            if status == "present":
                present_count += 1
            elif status == "pending_audit":
                pending_audit_count += 1

        # ── Chrono-Behavioral Pattern Evaluator ───────────────────────────
        absent_slots = await _build_absent_slot_clusters(
            student_id, attendance_map, session_subject_map, subjects_map,
        )
        absentee_rate = (total_planned - total_present) / total_planned if total_planned > 0 else 0.0

        insights = await _evaluate_behavioral_insights(
            student_id, absent_slots, attendance_map, session_subject_map,
        )

        return {
            "student_id": student_id,
            "generated_at_ms": now_ms,
            "horizon": {"subjects": subject_horizons},
            "offline_sync": {
                "present_count": present_count,
                "pending_audit_count": pending_audit_count,
                "records": sync_records,
            },
            "behavioral": {
                "absent_by_slot": absent_slots,
                "absentee_rate": round(absentee_rate, 4),
                "behavioral_insights": insights,
            },
        }


# ── Internal helpers ──────────────────────────────────────────────────────


async def _resolve_student_subjects(student_id: str) -> tuple[str | None, dict]:
    """Resolve the student's section and their enrolled subjects.

    Returns (section_id, {subject_id: {name, code, ...}}).
    """
    section_id = None
    subjects_map: dict = {}

    try:
        user_doc = await db.collection("users").document(student_id).get()
        if user_doc.exists:
            data = user_doc.to_dict() or {}
            section_id = data.get("section_id")
    except Exception as e:
        logger.error("Failed to resolve student %s subjects: %s", student_id, e)
        return None, {}

    if not section_id:
        return None, {}

    # Fetch section's subjects via timetable_assignments or legacy timetable_slots
    try:
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService
        assignments = await TimetableAssignmentService.get_by_section(section_id)
        for a in assignments:
            subj_id = a.get("subject_id")
            if subj_id and subj_id not in subjects_map:
                subjects_map[subj_id] = {"name": "", "code": ""}
    except Exception:
        from app.core.config import settings
        if settings.LEGACY_FALLBACK_ENABLED:
            from google.cloud.firestore import FieldFilter
            slot_query = (
                db.collection("timetable_slots")
                .where(filter=FieldFilter("section_id", "==", section_id))
            )
            async for doc in slot_query.stream():
                slot_data = doc.to_dict() or {}
                subj_id = slot_data.get("subject_id")
                if subj_id and subj_id not in subjects_map:
                    subjects_map[subj_id] = {"name": "", "code": ""}

        # Hydrate subject names
        for subj_id in list(subjects_map.keys()):
            try:
                subj_doc = await db.collection("subjects").document(subj_id).get()
                if subj_doc.exists:
                    sd = subj_doc.to_dict() or {}
                    subjects_map[subj_id] = {
                        "name": sd.get("subject_name", sd.get("name", "")),
                        "code": sd.get("subject_code", sd.get("code", "")),
                    }
            except Exception as e:
                logger.warning("Failed to hydrate subject %s: %s", subj_id, e)
    except Exception as e:
        logger.error("Failed to fetch timetable for section %s: %s", section_id, e)

    return section_id, subjects_map


async def _fetch_section_sessions(section_id: str) -> list[dict]:
    """Fetch all sessions (past + present) for the given section."""
    sessions = []
    try:
        from google.cloud.firestore import FieldFilter

        query = (
            db.collection("sessions")
            .where(filter=FieldFilter("section_id", "==", section_id))
        )
        async for doc in query.stream():
            data = doc.to_dict() or {}
            sessions.append({
                "session_id": doc.id,
                "subject_id": data.get("subject_id", ""),
                "status": data.get("status", ""),
                "scheduled_at": data.get("scheduled_at"),
                "created_at": data.get("created_at"),
            })
    except Exception as e:
        logger.error("Failed to fetch sessions for section %s: %s", section_id, e)

    return sessions


async def _fetch_student_attendance(
    student_id: str,
    session_ids: list[str],
) -> dict[str, dict]:
    """Fetch attendance records for the student across given session IDs.

    Returns {session_id: {status, trust_score, recorded_at_ms, ...}}.
    """
    attendance_map: dict[str, dict] = {}
    if not session_ids:
        return attendance_map

    try:
        from google.cloud.firestore import FieldFilter

        query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("student_id", "==", student_id))
        )
        async for doc in query.stream():
            data = doc.to_dict() or {}
            sid = data.get("session_id", "")
            if sid in session_ids:
                attendance_map[sid] = {
                    "status": data.get("status", "present"),
                    "trust_score": data.get("trust_score", 0),
                    "recorded_at_ms": data.get("recorded_at_ms", 0),
                    "flags": data.get("flags", []),
                }
    except Exception as e:
        logger.error("Failed to fetch attendance for student %s: %s", student_id, e)

    return attendance_map


async def _build_absent_slot_clusters(
    student_id: str,
    attendance_map: dict[str, dict],
    session_subject_map: dict[str, dict],
    subjects_map: dict,
) -> list[dict]:
    """Build absentee distribution grouped by day-of-week × time-slot."""
    day_slot_counter: dict[tuple[str, str], int] = defaultdict(int)

    for session_id, att in attendance_map.items():
        status = att.get("status", "")
        if status == "present":
            continue

        session_info = session_subject_map.get(session_id, {})
        scheduled_at = session_info.get("scheduled_at")
        if not scheduled_at:
            continue

        # Determine day of week
        if hasattr(scheduled_at, "strftime"):
            day_of_week = scheduled_at.strftime("%A")
            hour = scheduled_at.hour
        else:
            day_of_week = "Unknown"
            hour = 12

        # Bucket into time slots
        if hour < 12:
            time_slot = "Morning"
        elif hour < 16:
            time_slot = "Afternoon"
        else:
            time_slot = "Evening"

        day_slot_counter[(day_of_week, time_slot)] += 1

    return [
        {"day_of_week": day, "time_slot": slot, "absent_count": count}
        for (day, slot), count in sorted(day_slot_counter.items())
    ]


async def _evaluate_behavioral_insights(
    student_id: str,
    absent_slots: list[dict],
    attendance_map: dict[str, dict],
    session_subject_map: dict[str, dict],
) -> list[str]:
    """Generate human-readable insights when absentee anomaly thresholds are breached."""
    insights: list[str] = []

    # 1. Consecutive morning absence check
    morning_absences = sorted(
        [a for a in absent_slots if a.get("time_slot") == "Morning"],
        key=lambda x: _day_order(x.get("day_of_week", "")),
    )
    total_morning_absent = sum(a.get("absent_count", 0) for a in morning_absences)

    if total_morning_absent >= CONSECUTIVE_ABSENCE_WARNING:
        insights.append(
            f"You have missed {total_morning_absent} morning sessions. "
            f"Consistent morning absence may affect your overall attendance ratio."
        )

    # 2. High overall absentee warning
    total_absent = sum(a.get("absent_count", 0) for a in absent_slots)
    total_sessions = len(session_subject_map)
    if total_sessions > 0 and total_absent / total_sessions > 0.3:
        insights.append(
            f"Your absentee rate is {total_absent / total_sessions:.0%}, "
            f"which exceeds the 30% threshold. Consider improving attendance."
        )

    # 3. Pending audit quarantine warning
    pending_count = sum(
        1 for att in attendance_map.values()
        if att.get("status") == "pending_audit"
    )
    if pending_count > 0:
        insights.append(
            f"You have {pending_count} offline scan(s) pending audit review. "
            f"These will be finalised once the background sync verifies the device clock."
        )

    return insights


def _day_order(day_name: str) -> int:
    """Sort day names chronologically."""
    order = {
        "Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3,
        "Friday": 4, "Saturday": 5, "Sunday": 6,
    }
    return order.get(day_name, 99)
