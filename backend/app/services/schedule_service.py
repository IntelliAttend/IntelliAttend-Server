"""
Schedule Service - Fetch faculty schedules from Firestore
"""

from datetime import datetime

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
    def _can_start_session(slot_start: str, current_time: str) -> bool:
        """Check if session can be started (5 min before to 15 min after)"""
        # Parse times (format: "HH:MM")
        start_hour, start_min = map(int, slot_start.split(":"))
        current_hour, current_min = map(int, current_time.split(":"))

        # Convert to minutes
        start_minutes = start_hour * 60 + start_min
        current_minutes = current_hour * 60 + current_min

        # Check if within window (-5 to +60 minutes)
        diff = current_minutes - start_minutes
        return -5 <= diff <= 60

    @staticmethod
    async def get_faculty_schedule(faculty_id: str, date: str = None):
        """
        Get faculty schedule for a specific date

        Args:
            faculty_id: Faculty ID
            date: Date in YYYY-MM-DD format (defaults to today)
        """
        import asyncio

        from app.core.firebase import db

        # Parse date or use today
        if date:
            target_date = datetime.strptime(date, "%Y-%m-%d")
        else:
            target_date = datetime.now()

        day_name = ScheduleService._get_day_name(target_date)
        current_time = target_date.strftime("%H:%M")

        # Query timetable slots for this faculty and day
        slots_query = (
            db.collection("timetable_slots")
            .where(field_path="faculty_ids", op_string="array_contains", value=faculty_id)
            .where(field_path="day_of_week", op_string="==", value=day_name)
        )

        slots_stream = slots_query.stream()

        slot_docs = []
        async for doc in slots_stream:
            slot_docs.append(doc)

        async def fetch_slot_details(slot_doc):
            slot_data = slot_doc.to_dict()

            # Fetch details in parallel
            details_tasks = [
                db.collection("subjects").document(slot_data["subject_id"]).get(),
                db.collection("classrooms").document(slot_data["classroom_id"]).get(),
                db.collection("sections").document(slot_data["section_id"]).get()
            ]

            details_results = await asyncio.gather(*details_tasks)

            subject_doc = details_results[0]
            classroom_doc = details_results[1]
            section_doc = details_results[2]

            subject_data = subject_doc.to_dict() if subject_doc.exists else {}
            classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}
            section_data = section_doc.to_dict() if section_doc.exists else {}

            # Calculate status
            slot_status = ScheduleService._calculate_status(
                slot_data["start_time"], slot_data["end_time"], current_time
            )

            # Check if can start
            can_start = ScheduleService._can_start_session(slot_data["start_time"], current_time)

            return {
                "slot_id": slot_doc.id,
                "slot_number": slot_data.get("slot_number"),
                "subject_id": slot_data["subject_id"],
                "subject_name": subject_data.get("subject_name", "Unknown"),
                "subject_code": subject_data.get("subject_code", ""),
                "subject_short": subject_data.get("short_name", ""),
                "section_id": slot_data["section_id"],
                "section_name": section_data.get("section_name", ""),
                "classroom_id": slot_data["classroom_id"],
                "room_number": classroom_data.get("room_number", ""),
                "start_time": slot_data["start_time"],
                "end_time": slot_data["end_time"],
                "is_lab": slot_data.get("is_lab", False),
                "status": slot_status,
                "can_start": can_start and slot_status != "completed",
            }

        # Process all slots in parallel
        schedule_tasks = [fetch_slot_details(doc) for doc in slot_docs]
        schedule = await asyncio.gather(*schedule_tasks)

        # Sort by start time
        schedule.sort(key=lambda x: x["start_time"])

        return {
            "date": target_date.strftime("%Y-%m-%d"),
            "day": day_name,
            "current_time": current_time,
            "total_classes": len(schedule),
            "classes": schedule,
        }

    @staticmethod
    async def get_current_class(faculty_id: str):
        """Get faculty's current class (if any)"""
        schedule = await ScheduleService.get_faculty_schedule(faculty_id)

        # Find current class
        current_classes = [c for c in schedule["classes"] if c["status"] == "current"]

        if current_classes:
            return current_classes[0]

        # Find next upcoming class
        upcoming_classes = [c for c in schedule["classes"] if c["status"] == "upcoming"]
        if upcoming_classes:
            return {**upcoming_classes[0], "is_upcoming": True}

        return None

    @staticmethod
    async def get_student_schedule(section_id: str, date: str = None):
        """
        Get student schedule for a specific date (based on section)

        Args:
            section_id: Student's Section ID
            date: Date in YYYY-MM-DD format (defaults to today)
        """
        import asyncio

        # Parse date or use today
        if date:
            target_date = datetime.strptime(date, "%Y-%m-%d")
        else:
            target_date = datetime.now()

        day_name = ScheduleService._get_day_name(target_date)
        current_time = target_date.strftime("%H:%M")

        # Query timetable slots for this section and day
        slots_query = (
            db.collection("timetable_slots")
            .where(field_path="section_id", op_string="==", value=section_id)
            .where(field_path="day_of_week", op_string="==", value=day_name)
        )

        slots_stream = slots_query.stream()

        slot_docs = []
        async for doc in slots_stream:
            slot_docs.append(doc)

        async def fetch_slot_details(slot_doc):
            slot_data = slot_doc.to_dict()

            # Fetch details in parallel
            details_tasks = [
                db.collection("subjects").document(slot_data["subject_id"]).get(),
                db.collection("classrooms").document(slot_data["classroom_id"]).get(),
                db.collection("faculty").document(slot_data.get("faculty_ids", [""])[0]).get()
            ]

            details_results = await asyncio.gather(*details_tasks)

            subject_doc = details_results[0]
            classroom_doc = details_results[1]
            faculty_doc = details_results[2]

            subject_data = subject_doc.to_dict() if subject_doc.exists else {}
            classroom_data = classroom_doc.to_dict() if classroom_doc.exists else {}
            faculty_data = faculty_doc.to_dict() if faculty_doc.exists else {}

            # Calculate status
            slot_status = ScheduleService._calculate_status(
                slot_data["start_time"], slot_data["end_time"], current_time
            )

            return {
                "slot_id": slot_doc.id,
                "slot_number": slot_data.get("slot_number"),
                "subject_id": slot_data["subject_id"],
                "subject_name": subject_data.get("subject_name", "Unknown"),
                "subject_code": subject_data.get("subject_code", ""),
                "faculty_id": slot_data.get("faculty_ids", [""])[0],
                "faculty_name": faculty_data.get("name", "Unknown Faculty"),
                "classroom_id": slot_data["classroom_id"],
                "room_number": classroom_data.get("room_number", ""),
                "geofence": {
                    "latitude": classroom_data.get("latitude"),
                    "longitude": classroom_data.get("longitude"),
                    "radius": classroom_data.get("radius", settings.GPS_GEOFENCE_RADIUS_METERS)
                },
                "start_time": slot_data["start_time"],
                "end_time": slot_data["end_time"],
                "status": slot_status,
            }

        # Process all slots in parallel
        schedule_tasks = [fetch_slot_details(doc) for doc in slot_docs]
        schedule = await asyncio.gather(*schedule_tasks)

        # Sort by start time
        schedule.sort(key=lambda x: x["start_time"])

        return {
            "date": target_date.strftime("%Y-%m-%d"),
            "day": day_name,
            "current_time": current_time,
            "section_id": section_id,
            "total_classes": len(schedule),
            "classes": schedule,
        }

    @staticmethod
    async def validate_session_start(faculty_id: str, slot_id: str) -> dict:
        """
        Validate if faculty can start a session

        Returns slot details if valid, raises exception otherwise
        """
        from fastapi import HTTPException, status

        # Get slot
        slot_ref = db.collection("timetable_slots").document(slot_id)
        slot_doc = await slot_ref.get()

        if not slot_doc.exists:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Timetable slot not found"
            )

        slot_data = slot_doc.to_dict()

        # Verify faculty owns this slot
        if faculty_id not in slot_data.get("faculty_ids", []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="This class is not assigned to you"
            )

        # Check day
        current_day = ScheduleService._get_day_name(datetime.now())
        if slot_data.get("day_of_week") != current_day:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"This class is scheduled for {slot_data.get('day_of_week')}, not {current_day}",
            )

        # Check time window
        current_time = datetime.now().strftime("%H:%M")
        if not ScheduleService._can_start_session(slot_data["start_time"], current_time):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Session can only be started 5 minutes before to 15 minutes after scheduled time",
            )

        # Check for duplicate active sessions
        active_sessions = (
            db.collection("sessions")
            .where("faculty_id", "==", faculty_id)
            .where("status", "==", "active")
            .limit(1)
            .stream()
        )

        async for session in active_sessions:
            session_data_existing = session.to_dict()
            # If for the same slot, return it instead of error
            if session_data_existing.get("slot_id") == slot_id:
                return {
                    "slot_id": slot_id, 
                    "slot_data": slot_data, 
                    "valid": True, 
                    "existing_session": {**session_data_existing, "id": session.id}
                }
            
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You already have an active session for a different slot. Please end it before starting a new one.",
            )

        return {"slot_id": slot_id, "slot_data": slot_data, "valid": True}

    @staticmethod
    async def get_full_week_schedule(faculty_id: str, prefetched_slots: list = None):
        """
        Get entire week's schedule for a faculty.
        Returns a list of DaySchedule objects (as dicts).

        Phase 2.1 Optimization:
        - Single Firestore query (no day_of_week filter) instead of 7.
        - Deduplicate related IDs and batch-fetch in one parallel call.
        - Group by day_of_week in memory.
        """
        import asyncio
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

        # 1. Single query: fetch ALL slots for this faculty (unless prefetched)
        if prefetched_slots is None:
            slots_query = (
                db.collection("timetable_slots")
                .where(field_path="faculty_ids", op_string="array_contains", value=faculty_id)
            )
            slots_stream = slots_query.stream()
            all_slot_docs = [doc async for doc in slots_stream]
        else:
            all_slot_docs = prefetched_slots

        if not all_slot_docs:
            return [{"day": d, "classes": []} for d in days]

        # 2. Collect unique IDs for batch fetching
        subject_ids = set()
        classroom_ids = set()
        section_ids = set()

        slot_data_list = []
        for doc in all_slot_docs:
            data = doc.to_dict()
            data["_doc_id"] = doc.id
            slot_data_list.append(data)
            subject_ids.add(data["subject_id"])
            classroom_ids.add(data["classroom_id"])
            section_ids.add(data["section_id"])

        # 3. Batch fetch all related docs in parallel (one call per collection)
        async def batch_get(collection: str, ids: set) -> dict:
            if not ids:
                return {}
            tasks = [db.collection(collection).document(doc_id).get() for doc_id in ids]
            results = await asyncio.gather(*tasks)
            return {
                doc.id: (doc.to_dict() if doc.exists else {})
                for doc in results
            }

        subjects_map, classrooms_map, sections_map = await asyncio.gather(
            batch_get("subjects", subject_ids),
            batch_get("classrooms", classroom_ids),
            batch_get("sections", section_ids),
        )

        # 4. Enrich slots and group by day_of_week in memory
        day_buckets = {d: [] for d in days}

        for slot in slot_data_list:
            subject_data = subjects_map.get(slot["subject_id"], {})
            classroom_data = classrooms_map.get(slot["classroom_id"], {})
            section_data = sections_map.get(slot["section_id"], {})

            enriched = {
                "slot_id": slot["_doc_id"],
                "slot_number": slot.get("slot_number"),
                "subject_name": subject_data.get("subject_name", "Unknown"),
                "subject_code": subject_data.get("subject_code", ""),
                "section_name": section_data.get("section_name", ""),
                "room_number": classroom_data.get("room_number", ""),
                "start_time": slot["start_time"],
                "end_time": slot["end_time"],
                "status": "scheduled",
                "can_start": False  # Default for full dump, app will recalculate
            }

            day = slot.get("day_of_week", "Unknown")
            if day in day_buckets:
                day_buckets[day].append(enriched)

        # 5. Sort each day's classes by start_time and assemble
        result = []
        for d in days:
            classes = sorted(day_buckets[d], key=lambda x: x["start_time"])
            result.append({"day": d, "classes": classes})

        return result

    @staticmethod
    async def get_adhoc_sessions(faculty_id: str):
        """
        Get all future ad-hoc sessions for a faculty
        """
        import asyncio
        from datetime import date
        
        today = date.today().strftime("%Y-%m-%d")
        
        # Query adhoc_sessions for this faculty and date >= today
        # Note: Firestore inequality filters requires composite index if combined with other fields.
        # For now, we fetch all for this faculty and filter in-memory to avoid index requirement
        sessions_query = (
            db.collection("adhoc_sessions")
            .where("faculty_id", "==", faculty_id)
        )
        
        sessions_stream = sessions_query.stream()
        session_docs = []
        async for doc in sessions_stream:
            data = doc.to_dict()
            if data.get("date") >= today:
                session_docs.append(doc)
        
        if not session_docs:
            return []

        async def fetch_session_details(doc):
            data = doc.to_dict()
            
            details_tasks = [
                db.collection("subjects").document(data["subject_id"]).get(),
                db.collection("classrooms").document(data["classroom_id"]).get(),
                db.collection("sections").document(data["section_id"]).get()
            ]
            
            results = await asyncio.gather(*details_tasks)
            
            subj = results[0].to_dict() if results[0].exists else {}
            room = results[1].to_dict() if results[1].exists else {}
            sect = results[2].to_dict() if results[2].exists else {}

            return {
                "slot_id": doc.id,
                "subject_name": subj.get("subject_name", "Unknown"),
                "subject_code": subj.get("subject_code", ""),
                "section_name": sect.get("section_name", ""),
                "room_number": room.get("room_number", ""),
                "start_time": data["start_time"],
                "end_time": data["end_time"],
                "status": "upcoming",
                "can_start": False, # App will calculate
                "date": data["date"],
                "assignment_note": data.get("note")
            }

        sessions = await asyncio.gather(*[fetch_session_details(d) for d in session_docs])
        sessions.sort(key=lambda x: (x["date"], x["start_time"]))
        return sessions
