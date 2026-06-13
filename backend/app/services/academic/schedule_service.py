"""
Schedule Service - Fetch faculty schedules using normalized timetable schema.

Uses timetable_assignments + slot_definitions for all queries.
Falls back to legacy timetable_slots if new collections are empty.
"""

import asyncio
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class ScheduleService:
    """Handle schedule queries and validation"""

    @staticmethod
    def _get_day_name(date_obj: datetime) -> str:
        """Get day name from date"""
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        return days[date_obj.weekday()]

    @staticmethod
    def _calculate_status(slot_start: str, slot_end: str, current_time: str) -> str:
        """Calculate if class is completed, current, or upcoming"""
        if current_time > slot_end:
            return "completed"
        elif current_time >= slot_start:
            return "current"
        else:
            return "upcoming"

    @staticmethod
    def _can_start_session(slot_start: str, current_time: str, config: dict = None) -> bool:
        """Check if session can be started (using institutional timing buffers)"""
        start_hour, start_min = map(int, slot_start.split(":"))
        current_hour, current_min = map(int, current_time.split(":"))

        start_minutes = start_hour * 60 + start_min
        current_minutes = current_hour * 60 + current_min

        pre_min = config.get("scheduling", {}).get("window_pre_min", 5) if config else 5
        post_min = config.get("scheduling", {}).get("window_post_min", 60) if config else 60

        diff = current_minutes - start_minutes
        return -pre_min <= diff <= post_min

    @staticmethod
    async def _get_assignments_for_faculty(
        faculty_id: str, day_name: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Fetch assignments for a faculty, trying new schema first with legacy fallback."""
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        try:
            assignments = await TimetableAssignmentService.get_by_faculty_and_day(
                faculty_id=faculty_id, day_of_week=day_name, institution_id=institution_id,
            )
            if assignments:
                return assignments
        except Exception as e:
            logger.warning("New schema fetch failed for faculty %s: %s", faculty_id, e)

        # Legacy fallback: query timetable_slots (gated by LEGACY_FALLBACK_ENABLED)
        from app.core.config import settings
        if not settings.LEGACY_FALLBACK_ENABLED:
            return []

        seen_ids = set()
        legacy_docs = []

        query1 = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("faculty_emails", "array_contains", faculty_id))
            .where(filter=FieldFilter("day_of_week", "==", day_name))
        )
        async for doc in query1.stream():
            if doc.id not in seen_ids:
                legacy_docs.append(doc)
                seen_ids.add(doc.id)

        query2 = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("faculty_id", "==", faculty_id))
            .where(filter=FieldFilter("day_of_week", "==", day_name))
        )
        async for doc in query2.stream():
            if doc.id not in seen_ids:
                legacy_docs.append(doc)
                seen_ids.add(doc.id)

        result = []
        for doc in legacy_docs:
            data = doc.to_dict() or {}
            data["id"] = doc.id
            data["_is_legacy"] = True
            result.append(data)
        return result

    @staticmethod
    async def get_faculty_schedule(faculty_id: str, date: str = None):
        """
        Get faculty schedule for a specific date with Dynamic Overrides and Configurable Windows.
        Uses timetable_assignments (new schema) with legacy fallback.
        """
        from app.services.infra.config_service import ConfigService

        tenant_id = await ConfigService.resolve_tenant_id(faculty_id)
        config = await ConfigService.get_institution_config(tenant_id) if tenant_id else None

        if date:
            target_date = datetime.strptime(date, "%Y-%m-%d")
        else:
            target_date = datetime.now(ZoneInfo("Asia/Kolkata"))

        day_name = ScheduleService._get_day_name(target_date)
        current_time = target_date.strftime("%H:%M")

        assignments = await ScheduleService._get_assignments_for_faculty(
            faculty_id, day_name, institution_id=tenant_id,
        )

        date_str = target_date.strftime("%Y-%m-%d")
        overrides_query = db.collection("timetable_overrides").where(
            filter=FieldFilter("date", "==", date_str)
        )
        overrides_stream = overrides_query.stream()
        overrides = {}  # key: slot_id -> override_data
        async for doc in overrides_stream:
            od = doc.to_dict()
            overrides[od.get("slot_id")] = od

        # Check substitute overrides for this faculty
        sub_overrides_query = (
            db.collection("timetable_overrides")
            .where(filter=FieldFilter("date", "==", date_str))
            .where(filter=FieldFilter("substitute_id", "==", faculty_id))
        )
        async for doc in sub_overrides_query.stream():
            data = doc.to_dict()
            orig_id = data.get("slot_id", "")
            if orig_id:
                try:
                    # Try new schema first
                    from app.services.academic.timetable_assignment_service import TimetableAssignmentService
                    orig = await TimetableAssignmentService.get_by_id(orig_id)
                    if orig:
                        orig["_is_legacy"] = False
                        assignments.append(orig)
                    else:
                        # Fallback to legacy
                        orig_doc = await db.collection("timetable_slots").document(orig_id).get()
                        if orig_doc.exists:
                            odata = orig_doc.to_dict()
                            odata["id"] = orig_doc.id
                            odata["_is_legacy"] = True
                            assignments.append(odata)
                except Exception:
                    pass

        async def fetch_slot_details(assignment):
            slot_id = assignment.get("id", assignment.get("slot_id", ""))
            override = overrides.get(slot_id)

            if override and override.get("type") == "CANCELLATION":
                return None

            from app.core.doc_cache import get_cached_doc

            details_tasks = [
                get_cached_doc("subjects", assignment.get("subject_id", "")),
                get_cached_doc("classrooms", assignment.get("classroom_id", "")),
                get_cached_doc("sections", assignment.get("section_id", "")),
            ]

            details_results = await asyncio.gather(*details_tasks)
            subject_data = details_results[0] or {}
            classroom_data = details_results[1] or {}
            section_data = details_results[2] or {}

            slot_start = assignment.get("start_time", "")
            slot_end = assignment.get("end_time", "")

            slot_status = ScheduleService._calculate_status(
                slot_start, slot_end, current_time
            )

            can_start = ScheduleService._can_start_session(
                slot_start, current_time, config
            )

            subject_name = subject_data.get("subject_name", "Unknown")
            is_substitute_view = override and override.get("substitute_id") == faculty_id
            is_substituted_out = (
                override and override.get("type") == "SUBSTITUTION" and not is_substitute_view
            )

            if override and override.get("type") == "SUBSTITUTION":
                if is_substitute_view:
                    subject_name = f"{subject_name} (SUBSTITUTION)"
                else:
                    subject_name = f"{subject_name} (SUBSTITUTED OUT)"

            return {
                "slot_id": slot_id,
                "slot_number": assignment.get("slot_number"),
                "subject_id": assignment.get("subject_id", ""),
                "subject_name": subject_name,
                "subject_code": subject_data.get("subject_code", ""),
                "section_id": assignment.get("section_id", ""),
                "section_name": section_data.get("section_name", ""),
                "classroom_id": assignment.get("classroom_id", ""),
                "room_number": classroom_data.get("room_number", ""),
                "start_time": slot_start,
                "end_time": slot_end,
                "is_lab": assignment.get("is_lab", False),
                "status": slot_status,
                "can_start": can_start and slot_status != "completed" and not is_substituted_out,
                "system_message": (
                    "You have been substituted out for this session."
                    if is_substituted_out
                    else (override.get("message") if override else None)
                ),
            }

        schedule_tasks = [fetch_slot_details(a) for a in assignments]
        raw_schedule = await asyncio.gather(*schedule_tasks)

        seen_slots = set()
        schedule = []
        for s in raw_schedule:
            if s and s["slot_id"] not in seen_slots:
                schedule.append(s)
                seen_slots.add(s["slot_id"])

        schedule.sort(key=lambda x: x["start_time"])

        return {
            "date": date_str,
            "day": day_name,
            "current_time": current_time,
            "total_classes": len(schedule),
            "classes": schedule,
        }

    @staticmethod
    async def validate_session_start(faculty_id: str, slot_id: str) -> dict:
        """
        Validates if a session can be started for the given slot.
        Checks faculty authorization, day/time windows, and existing active sessions.
        Tries timetable_assignments first, falls back to timetable_slots.
        """
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        # 1. Fetch Slot — try new schema first
        assignment = await TimetableAssignmentService.get_by_id(slot_id)
        slot_data = None

        if assignment:
            slot_data = assignment
            slot_data["id"] = slot_id
        else:
            from app.core.config import settings
            if not settings.LEGACY_FALLBACK_ENABLED:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Schedule slot not found.",
                )
            slot_ref = db.collection("timetable_slots").document(slot_id)
            slot_doc = await slot_ref.get()
            if not slot_doc.exists:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Schedule slot not found in database.",
                )
            slot_data = slot_doc.to_dict()
            slot_data["id"] = slot_doc.id

        # 2. Verify Faculty Authorization (Email array)
        if faculty_id not in slot_data.get("faculty_emails", []):
            if slot_data.get("faculty_id") != faculty_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized for this schedule slot.",
                )

        # 3. Check for existing ACTIVE session for this slot
        existing_query = (
            db.collection("sessions")
            .where(filter=FieldFilter("slot_id", "==", slot_id))
            .where(filter=FieldFilter("status", "==", "active"))
            .limit(1)
        )
        existing_stream = existing_query.stream()
        async for doc in existing_stream:
            data = doc.to_dict()
            data["id"] = doc.id
            return {"existing_session": data, "slot_data": slot_data}

        # 4. Verify Day of Week
        target_date = datetime.now(ZoneInfo("Asia/Kolkata"))
        day_name = ScheduleService._get_day_name(target_date)
        if slot_data.get("day_of_week") != day_name and slot_data.get("day") != day_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"This class is scheduled for {slot_data.get('day_of_week')}, "
                    f"not today ({day_name})."
                ),
            )

        # 5. Check Timing Window (Configurable)
        current_time = target_date.strftime("%H:%M")
        from app.services.infra.config_service import ConfigService

        tenant_id = await ConfigService.resolve_tenant_id(faculty_id)
        config = await ConfigService.get_institution_config(tenant_id) if tenant_id else None

        slot_start = slot_data.get("start_time", "")
        if not slot_start and assignment:
            # Try resolving from slot_definitions
            from app.services.academic.slot_definition_service import SlotDefinitionService
            defs = await SlotDefinitionService.get_definitions(tenant_id)
            slot_def = SlotDefinitionService.resolve_slot(
                assignment.get("slot_id", ""), defs or {}
            )
            if slot_def:
                slot_start = slot_def.get("start", "")

        if not ScheduleService._can_start_session(slot_start, current_time, config):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(f"Classes can only be started within the scheduled window ({slot_start})."),
            )

        return {"slot_data": slot_data}

    @staticmethod
    async def get_current_class(faculty_id: str):
        """Get faculty's current class (if any)"""
        schedule = await ScheduleService.get_faculty_schedule(faculty_id)
        current_classes = [c for c in schedule["classes"] if c["status"] == "current"]
        return current_classes[0] if current_classes else None

    @staticmethod
    async def check_room_availability(room_id: str, day: str, start: str, end: str) -> bool:
        from app.services.academic.slot_definition_service import SlotDefinitionService
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        try:
            assignments = await TimetableAssignmentService.get_by_classroom_and_day(room_id, day)
        except Exception:
            assignments = []

        if not assignments:
            from app.core.config import settings
            if not settings.LEGACY_FALLBACK_ENABLED:
                return True
            query = (
                db.collection("timetable_slots")
                .where(filter=FieldFilter("classroom_id", "==", room_id))
                .where(filter=FieldFilter("day_of_week", "==", day))
            )
            async for doc in query.stream():
                slot = doc.to_dict()
                if not (end <= slot.get("start_time", "") or start >= slot.get("end_time", "")):
                    return False
            return True

        for a in assignments:
            s = a.get("start_time", "")
            e = a.get("end_time", "")
            if not (end <= s or start >= e):
                return False
        return True

    @staticmethod
    async def check_faculty_availability(email: str, day: str, start: str, end: str) -> bool:
        from app.services.academic.slot_definition_service import SlotDefinitionService
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        try:
            assignments = await TimetableAssignmentService.get_by_faculty_and_day(email, day)
        except Exception:
            assignments = []

        if not assignments:
            from app.core.config import settings
            if not settings.LEGACY_FALLBACK_ENABLED:
                return True
            query = (
                db.collection("timetable_slots")
                .where(filter=FieldFilter("faculty_emails", "array_contains", email))
                .where(filter=FieldFilter("day_of_week", "==", day))
            )
            async for doc in query.stream():
                slot = doc.to_dict()
                if not (end <= slot.get("start_time", "") or start >= slot.get("end_time", "")):
                    return False
            return True

        for a in assignments:
            s = a.get("start_time", "")
            e = a.get("end_time", "")
            if not (end <= s or start >= e):
                return False
        return True

    @staticmethod
    async def get_adhoc_sessions(faculty_id: str) -> list[dict[str, Any]]:
        from google.cloud.firestore import FieldFilter

        query = db.collection("adhoc_sessions").where(
            filter=FieldFilter("faculty_id", "==", faculty_id)
        )
        sessions = []
        seen = set()
        async for doc in query.stream():
            data = doc.to_dict()
            data["id"] = doc.id
            sid = data.get("slot_id") or doc.id
            if sid not in seen:
                sessions.append(data)
                seen.add(sid)

        if not sessions:
            return []

        from app.core.doc_cache import get_cached_doc

        subject_ids = {s.get("subject_id") for s in sessions if s.get("subject_id")}
        section_ids = {s.get("section_id") for s in sessions if s.get("section_id")}
        classroom_ids = {s.get("classroom_id") for s in sessions if s.get("classroom_id")}

        tasks = []
        for sid in subject_ids:
            tasks.append(get_cached_doc("subjects", sid))
        for sid in section_ids:
            tasks.append(get_cached_doc("sections", sid))
        for cid in classroom_ids:
            tasks.append(get_cached_doc("classrooms", cid))

        results = await asyncio.gather(*tasks, return_exceptions=True)
        lookup = {}
        for doc_id, r in zip(
            list(subject_ids) + list(section_ids) + list(classroom_ids), results
        ):
            if isinstance(r, Exception) or r is None:
                continue
            lookup[doc_id] = r

        enriched = []
        for s in sessions:
            sub = lookup.get(s.get("subject_id", ""), {})
            sec = lookup.get(s.get("section_id", ""), {})
            cls_room = lookup.get(s.get("classroom_id", ""), {})
            enriched.append({
                "slot_id": s.get("slot_id") or s["id"],
                "subject_id": s.get("subject_id", ""),
                "subject_name": sub.get("subject_name") or sub.get("name", "Unknown"),
                "subject_code": sub.get("subject_code", ""),
                "section_id": s.get("section_id", ""),
                "section_name": sec.get("section_name", "Unknown"),
                "classroom_id": s.get("classroom_id", ""),
                "room_number": cls_room.get("room_number", ""),
                "start_time": s.get("start_time", ""),
                "end_time": s.get("end_time", ""),
                "date": s.get("date", ""),
                "assignment_note": s.get("note") or s.get("assignment_note"),
                "status": "upcoming",
                "can_start": True,
            })

        return enriched

    @staticmethod
    async def get_full_week_schedule(
        faculty_id: str, prefetched_slots: list | None = None
    ) -> list[dict[str, Any]]:
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        if prefetched_slots is not None:
            # prefetched_slots is unused in new schema but kept for API compatibility
            raw = []
            for doc in prefetched_slots:
                data = doc.to_dict() if hasattr(doc, "to_dict") else doc
                raw.append(data)
            if raw:
                return await _build_weekly_from_raw(raw)
        else:
            try:
                assignments = await TimetableAssignmentService.get_all_by_faculty(faculty_id)
                if assignments:
                    return await _build_weekly_from_raw(assignments)
            except Exception as e:
                logger.debug("New schema week schedule failed: %s", e)

        # Legacy fallback
        from app.core.config import settings
        if not settings.LEGACY_FALLBACK_ENABLED:
            return await _build_weekly_from_raw([])
        query = db.collection("timetable_slots").where(
            filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
        )
        prefetched_slots = [doc async for doc in query.stream()]
        raw = []
        for doc in prefetched_slots:
            data = doc.to_dict() if hasattr(doc, "to_dict") else doc
        return await _build_weekly_from_raw(raw)

    @staticmethod
    async def get_master_timetable():
        from app.core.redis import redis_client
        from app.core.json_serializer import safe_json_dumps

        # Try to get from Redis first
        if redis_client:
            try:
                cached = await redis_client.get("timetable:master")
                if cached:
                    return json.loads(cached)
            except Exception as e:
                logger.error("Redis error in get_master_timetable: %s", e)

        from app.services.academic.slot_definition_service import SlotDefinitionService
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        try:
            assignments = await TimetableAssignmentService.get_all_raw()
            if assignments:
                defs = await SlotDefinitionService.get_definitions()
                if defs:
                    for a in assignments:
                        slot_def = SlotDefinitionService.resolve_slot(
                            a.get("slot_id", ""), defs
                        )
                        if slot_def:
                            a["start_time"] = slot_def.get("start", "")
                            a["end_time"] = slot_def.get("end", "")
                
                # Cache the master timetable in Redis for 1 hour
                if redis_client:
                    try:
                        await redis_client.set("timetable:master", safe_json_dumps(assignments), ex=3600)
                    except Exception as e:
                        logger.error("Redis write error in get_master_timetable: %s", e)
                return assignments
        except Exception as e:
            logger.debug("New schema master timetable failed: %s", e)

        # Legacy fallback
        from app.core.config import settings
        if not settings.LEGACY_FALLBACK_ENABLED:
            return []
        docs = db.collection("timetable_slots").stream()
        slots = []
        async for doc in docs:
            slots.append({"id": doc.id, **doc.to_dict()})
        return slots


async def _build_weekly_from_raw(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build weekly schedule grouped by day from raw assignment/slot data."""
    if not raw:
        return []

    from app.core.doc_cache import get_cached_doc

    subject_ids = {s["subject_id"] for s in raw if s.get("subject_id")}
    section_ids = {s["section_id"] for s in raw if s.get("section_id")}
    classroom_ids = {s["classroom_id"] for s in raw if s.get("classroom_id")}

    tasks = []
    for sid in subject_ids:
        tasks.append(get_cached_doc("subjects", sid))
    for sid in section_ids:
        tasks.append(get_cached_doc("sections", sid))
    for cid in classroom_ids:
        tasks.append(get_cached_doc("classrooms", cid))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    lookup = {}
    for doc_id, r in zip(
        list(subject_ids) + list(section_ids) + list(classroom_ids), results
    ):
        if isinstance(r, Exception) or r is None:
            continue
        lookup[doc_id] = r

    days_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    grouped: dict[str, list] = {d: [] for d in days_order}

    for s in raw:
        day = s.get("day_of_week") or s.get("day", "")
        if day not in grouped:
            continue
        sub = lookup.get(s.get("subject_id", ""), {})
        sec = lookup.get(s.get("section_id", ""), {})
        cls_room = lookup.get(s.get("classroom_id", ""), {})
        grouped[day].append({
            "slot_id": s.get("id") or s.get("slot_id", ""),
            "subject_id": s.get("subject_id", ""),
            "subject_name": sub.get("subject_name") or sub.get("name", "Unknown"),
            "subject_code": sub.get("subject_code", ""),
            "section_id": s.get("section_id", ""),
            "section_name": sec.get("section_name", "Unknown"),
            "classroom_id": s.get("classroom_id", ""),
            "room_number": cls_room.get("room_number", ""),
            "start_time": s.get("start_time", ""),
            "end_time": s.get("end_time", ""),
            "status": "upcoming",
            "can_start": False,
        })

    weekly = []
    for day in days_order:
        if grouped[day]:
            grouped[day].sort(key=lambda x: x["start_time"])
            weekly.append({"day": day, "classes": grouped[day]})

    return weekly

