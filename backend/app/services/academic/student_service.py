"""
Student Service - Aggregates all student-related data
Acts as a unified data source for the mobile app
"""

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from google.cloud.firestore import FieldFilter

from app.core.firebase import db
from app.services.academic.schedule_service import ScheduleService

logger = logging.getLogger(__name__)


class StudentService:
    @staticmethod
    async def get_full_profile(student_id: str) -> dict[str, Any]:
        """
        Fetches everything about a student in one call:
        - Profile (Normalized & Schema-verified)
        - Section Details
        - Today's Timetable
        """
        email = student_id.strip().lower()

        student_ref = db.collection("students").document(email)
        student_doc = await student_ref.get()

        if not student_doc.exists:
            legacy_ref = db.collection("students").document(student_id.strip().upper())
            student_doc = await legacy_ref.get()
            if not student_doc.exists:
                logger.warning(f"Student {student_id} not found after normalization check")
                return {"error": "STUDENT_NOT_FOUND"}
            logger.info(f"Auto-linking legacy record {student_id} to {email}")
            await student_ref.set(student_doc.to_dict(), merge=True)

        student_data = student_doc.to_dict()

        if not student_data.get("profile_pic_url"):
            student_data["profile_pic_url"] = (
                f"https://api.dicebear.com/7.x/identicon/svg?seed={email}"
            )

        section_id = student_data.get("section_id")

        enrichment_tasks = {}
        if section_id:
            enrichment_tasks["section"] = db.collection("sections").document(section_id).get()

        keys = list(enrichment_tasks.keys())
        results = await asyncio.gather(*enrichment_tasks.values(), return_exceptions=True)
        mapped_results = dict(zip(keys, results))

        section_res = mapped_results.get("section")
        if section_res and not isinstance(section_res, Exception) and section_res.exists:
            student_data["section_details"] = section_res.to_dict()

        schedule = []
        if section_id:
            day_name = ScheduleService._get_day_name(datetime.now(ZoneInfo("Asia/Kolkata")))
            schedule = await StudentService._fetch_timetable_for_section(section_id, day_name)

        student_data["today_schedule"] = schedule

        current_time_str = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%H:%M")

        ongoing = next(
            (s for s in schedule if s["start_time"] <= current_time_str <= s["end_time"]), None
        )

        if section_id:
            try:
                active_query = (
                    db.collection("sessions")
                    .where(filter=FieldFilter("section_id", "==", section_id))
                    .where(filter=FieldFilter("status", "==", "active"))
                    .limit(1)
                    .stream()
                )

                async for doc in active_query:
                    active_data = doc.to_dict()
                    ongoing = {
                        "session_id": doc.id,
                        "subject": active_data.get("subject_name", active_data.get("subject_id")),
                        "room": active_data.get("room_id"),
                        "faculty": active_data.get("faculty_name", "Live Faculty"),
                        "start_time": active_data.get("ignition_time", current_time_str),
                        "is_live": True,
                    }
            except Exception as e:
                logger.error(f"Failed to fetch live session for student enrichment: {e}")

        student_data["ongoing_class"] = ongoing

        return student_data

    @staticmethod
    async def _fetch_timetable_for_section(
        section_id: str, day_name: str
    ) -> list[dict[str, Any]]:
        """Fetch timetable for a section using new schema with legacy fallback."""
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        try:
            enriched = await TimetableAssignmentService.get_by_section_and_day(
                section_id, day_name
            )
            if enriched:
                result = []
                for a in enriched:
                    rel_tasks = {
                        "subj": db.collection("subjects").document(a.get("subject_id", "")).get(),
                        "room": db.collection("classrooms")
                        .document(a.get("classroom_id", ""))
                        .get(),
                        "fac": db.collection("faculties").document(a.get("faculty_id", "")).get(),
                    }
                    r_keys = list(rel_tasks.keys())
                    r_vals = await asyncio.gather(*rel_tasks.values(), return_exceptions=True)
                    r_map = dict(zip(r_keys, r_vals))

                    def get_val(key, field, default):
                        res = r_map.get(key)
                        if res and not isinstance(res, Exception) and res.exists:
                            return res.to_dict().get(field, default)
                        return default

                    result.append({
                        "slot_id": a.get("id", ""),
                        "start_time": a.get("start_time", ""),
                        "end_time": a.get("end_time", ""),
                        "subject": get_val("subj", "name", a.get("subject_id")),
                        "room": get_val("room", "room_number", a.get("classroom_id")),
                        "faculty": get_val("fac", "name", "Unknown Faculty"),
                    })
                result.sort(key=lambda x: x["start_time"])
                return result
        except Exception as e:
            logger.debug("New schema timetable fetch failed: %s", e)

        # Legacy fallback
        from app.core.config import settings
        if not settings.LEGACY_FALLBACK_ENABLED:
            return []
        slots_stream = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("section_id", "==", section_id))
            .where(filter=FieldFilter("day", "==", day_name))
            .stream()
        )
        slot_docs = [doc async for doc in slots_stream]

        async def enrich_slot(doc):
            data = doc.to_dict()
            rel_tasks = {
                "subj": db.collection("subjects").document(data.get("subject_id", "")).get(),
                "room": db.collection("classrooms")
                .document(data.get("classroom_id", ""))
                .get(),
                "fac": db.collection("faculties").document(data.get("faculty_id", "")).get(),
            }
            r_keys = list(rel_tasks.keys())
            r_vals = await asyncio.gather(*rel_tasks.values(), return_exceptions=True)
            r_map = dict(zip(r_keys, r_vals))

            def get_val(key, field, default):
                res = r_map.get(key)
                if res and not isinstance(res, Exception) and res.exists:
                    return res.to_dict().get(field, default)
                return default

            return {
                "slot_id": doc.id,
                "start_time": data.get("start_time"),
                "end_time": data.get("end_time"),
                "subject": get_val("subj", "name", data.get("subject_id")),
                "room": get_val("room", "room_number", data.get("classroom_id")),
                "faculty": get_val("fac", "name", "Unknown Faculty"),
            }

        if slot_docs:
            schedule = await asyncio.gather(*[enrich_slot(d) for d in slot_docs])
            schedule.sort(key=lambda x: x["start_time"])
            return schedule
        return []

    @staticmethod
    async def get_by_roll_number(roll_number: str) -> dict[str, Any] | None:
        """Fetch student by roll number (Secondary lookup)."""
        normalized_roll = roll_number.strip().upper()
        # Query by field, not Doc ID
        docs = (
            db.collection("students")
            .where(filter=FieldFilter("roll_number", "==", normalized_roll))
            .limit(1)
            .stream()
        )
        async for doc in docs:
            data = doc.to_dict()
            data["email_id"] = doc.id
            return data
        return None
