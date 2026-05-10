"""
Schedule Service - Fetch faculty schedules from Firestore
"""

import asyncio
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from google.cloud.firestore import FieldFilter

from app.core.firebase import db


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
        # Parse times (format: "HH:MM")
        start_hour, start_min = map(int, slot_start.split(":"))
        current_hour, current_min = map(int, current_time.split(":"))

        # Convert to minutes
        start_minutes = start_hour * 60 + start_min
        current_minutes = current_hour * 60 + current_min

        # Get thresholds from config (Fallback to defaults)
        pre_min = config.get("scheduling", {}).get("window_pre_min", 5) if config else 5
        post_min = config.get("scheduling", {}).get("window_post_min", 60) if config else 60

        # Check if within window (-pre to +post minutes)
        diff = current_minutes - start_minutes
        return -pre_min <= diff <= post_min

    @staticmethod
    async def get_faculty_schedule(faculty_id: str, date: str = None):
        """
        Get faculty schedule for a specific date with Dynamic Overrides and Configurable Windows
        """
        from app.services.config_service import ConfigService

        # 0. Resolve Tenant & Config
        tenant_id = await ConfigService.resolve_tenant_id(faculty_id)
        config = await ConfigService.get_institution_config(tenant_id) if tenant_id else None

        # 1. Parse date or use today
        if date:
            target_date = datetime.strptime(date, "%Y-%m-%d")
        else:
            target_date = datetime.now()

        day_name = ScheduleService._get_day_name(target_date)
        current_time = target_date.strftime("%H:%M")

        # 2. Query timetable slots for this faculty (both faculty_id and faculty_emails) and day
        # Query 1: Check faculty_emails array (for email-based lookups)
        query1 = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("faculty_emails", "array_contains", faculty_id))
            .where(filter=FieldFilter("day_of_week", "==", day_name))
        )

        # Query 2: Check faculty_id string field (for ID-based lookups)
        query2 = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("faculty_id", "==", faculty_id))
            .where(filter=FieldFilter("day_of_week", "==", day_name))
        )

        # Collect all docs from both queries, deduplicate by ID
        slot_docs = []
        seen_ids = set()

        async for doc in query1.stream():
            if doc.id not in seen_ids:
                slot_docs.append(doc)
                seen_ids.add(doc.id)

        async for doc in query2.stream():
            if doc.id not in seen_ids:
                slot_docs.append(doc)
                seen_ids.add(doc.id)

        # 3. Query Overrides for this date
        date_str = target_date.strftime("%Y-%m-%d")
        overrides_query = db.collection("timetable_overrides").where(
            filter=FieldFilter("date", "==", date_str)
        )
        overrides_stream = overrides_query.stream()
        overrides = {doc.to_dict()["slot_id"]: doc.to_dict() async for doc in overrides_stream}

        # 4. Check if this faculty is a SUBSTITUTE for any other slots today
        sub_overrides_query = (
            db.collection("timetable_overrides")
            .where(filter=FieldFilter("date", "==", date_str))
            .where(filter=FieldFilter("substitute_id", "==", faculty_id))
        )
        sub_overrides_stream = sub_overrides_query.stream()
        async for doc in sub_overrides_stream:
            data = doc.to_dict()
            orig_slot = await db.collection("timetable_slots").document(data["slot_id"]).get()
            if orig_slot.exists:
                slot_docs.append(orig_slot)

        async def fetch_slot_details(slot_doc):
            slot_id = slot_doc.id
            slot_data = slot_doc.to_dict()
            override = overrides.get(slot_id)

            if override and override.get("type") == "CANCELLATION":
                return None

            details_tasks = [
                db.collection("subjects").document(slot_data["subject_id"]).get(),
                db.collection("classrooms").document(slot_data["classroom_id"]).get(),
                db.collection("sections").document(slot_data["section_id"]).get(),
            ]

            details_results = await asyncio.gather(*details_tasks)
            subject_data = details_results[0].to_dict() if details_results[0].exists else {}
            classroom_data = details_results[1].to_dict() if details_results[1].exists else {}
            section_data = details_results[2].to_dict() if details_results[2].exists else {}

            slot_status = ScheduleService._calculate_status(
                slot_data["start_time"], slot_data["end_time"], current_time
            )

            can_start = ScheduleService._can_start_session(
                slot_data["start_time"], current_time, config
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
                "slot_number": slot_data.get("slot_number"),
                "subject_id": slot_data["subject_id"],
                "subject_name": subject_name,
                "subject_code": subject_data.get("subject_code", ""),
                "section_id": slot_data["section_id"],
                "section_name": section_data.get("section_name", ""),
                "classroom_id": slot_data["classroom_id"],
                "room_number": classroom_data.get("room_number", ""),
                "start_time": slot_data["start_time"],
                "end_time": slot_data["end_time"],
                "is_lab": slot_data.get("is_lab", False),
                "status": slot_status,
                "can_start": can_start and slot_status != "completed" and not is_substituted_out,
                "system_message": (
                    "You have been substituted out for this session."
                    if is_substituted_out
                    else (override.get("message") if override else None)
                ),
            }

        schedule_tasks = [fetch_slot_details(doc) for doc in slot_docs]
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
        """
        # 1. Fetch Slot
        slot_ref = db.collection("timetable_slots").document(slot_id)
        slot_doc = await slot_ref.get()

        if not slot_doc.exists:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Schedule slot not found in database."
            )

        slot_data = slot_doc.to_dict()
        slot_data["id"] = slot_doc.id  # Match SPEC

        # 2. Verify Faculty Authorization (Email array)
        if faculty_id not in slot_data.get("faculty_emails", []):
            # Fallback check for faculty_id field
            if slot_data.get("faculty_id") != faculty_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized for this schedule slot.",
                )

        # 3. Check for existing ACTIVE session for this slot
        # This prevents duplicate sessions for the same class/slot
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
        target_date = datetime.now()
        day_name = ScheduleService._get_day_name(target_date)
        if slot_data.get("day_of_week") != day_name and slot_data.get("day") != day_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"This class is scheduled for {slot_data.get('day_of_week')}, not today ({day_name}).",
            )

        # 5. Check Timing Window (Configurable)
        current_time = target_date.strftime("%H:%M")
        from app.services.config_service import ConfigService

        tenant_id = await ConfigService.resolve_tenant_id(faculty_id)
        config = await ConfigService.get_institution_config(tenant_id) if tenant_id else None

        if not ScheduleService._can_start_session(slot_data["start_time"], current_time, config):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Classes can only be started within the scheduled window ({slot_data['start_time']}).",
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
        query = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("classroom_id", "==", room_id))
            .where(filter=FieldFilter("day_of_week", "==", day))
        )
        async for doc in query.stream():
            slot = doc.to_dict()
            if not (end <= slot["start_time"] or start >= slot["end_time"]):
                return False
        return True

    @staticmethod
    async def check_faculty_availability(email: str, day: str, start: str, end: str) -> bool:
        query = (
            db.collection("timetable_slots")
            .where(filter=FieldFilter("faculty_emails", "array_contains", email))
            .where(filter=FieldFilter("day_of_week", "==", day))
        )
        async for doc in query.stream():
            slot = doc.to_dict()
            if not (end <= slot["start_time"] or start >= slot["end_time"]):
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

        subject_ids = {s.get("subject_id") for s in sessions if s.get("subject_id")}
        section_ids = {s.get("section_id") for s in sessions if s.get("section_id")}
        classroom_ids = {s.get("classroom_id") for s in sessions if s.get("classroom_id")}

        tasks = []
        for sid in subject_ids:
            tasks.append(db.collection("subjects").document(sid).get())
        for sid in section_ids:
            tasks.append(db.collection("sections").document(sid).get())
        for cid in classroom_ids:
            tasks.append(db.collection("classrooms").document(cid).get())

        results = await asyncio.gather(*tasks, return_exceptions=True)
        lookup = {}
        for r in results:
            if isinstance(r, Exception) or not r.exists:
                continue
            lookup[r.id] = r.to_dict()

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
        if prefetched_slots is None:
            query = db.collection("timetable_slots").where(
                filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
            )
            prefetched_slots = [doc async for doc in query.stream()]

        raw = []
        for doc in prefetched_slots:
            data = doc.to_dict() if hasattr(doc, "to_dict") else doc
            raw.append(data)

        if not raw:
            return []

        subject_ids = {s["subject_id"] for s in raw if s.get("subject_id")}
        section_ids = {s["section_id"] for s in raw if s.get("section_id")}
        classroom_ids = {s["classroom_id"] for s in raw if s.get("classroom_id")}

        tasks = []
        for sid in subject_ids:
            tasks.append(db.collection("subjects").document(sid).get())
        for sid in section_ids:
            tasks.append(db.collection("sections").document(sid).get())
        for cid in classroom_ids:
            tasks.append(db.collection("classrooms").document(cid).get())

        results = await asyncio.gather(*tasks, return_exceptions=True)
        lookup = {}
        for r in results:
            if isinstance(r, Exception) or not r.exists:
                continue
            lookup[r.id] = r.to_dict()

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

    @staticmethod
    async def get_master_timetable():
        docs = db.collection("timetable_slots").stream()
        slots = []
        async for doc in docs:
            slots.append({"id": doc.id, **doc.to_dict()})
        return slots
