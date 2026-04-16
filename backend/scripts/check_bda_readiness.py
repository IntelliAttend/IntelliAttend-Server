import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter

from app.core.firebase import db
from app.services.schedule_service import ScheduleService


async def check_session_readiness():
    faculty_email = "fac99@mrcet.ac.in"
    current_time = datetime.now().strftime("%H:%M")
    print(f"🕒 Current System Time: {current_time}")
    print(f"🔍 Checking readiness for {faculty_email}...")

    # 1. Check timetable_slots for the specific BDA slot
    print("\n--- Timetable Slots (Sunday) ---")
    slots_query = (
        db.collection("timetable_slots")
        .where(filter=FieldFilter("faculty_emails", "array_contains", faculty_email))
        .where(filter=FieldFilter("day_of_week", "==", "Sunday"))
        .stream()
    )

    async for doc in slots_query:
        data = doc.to_dict()
        start = data.get("start_time")
        end = data.get("end_time")
        subj = data.get("subject_name")

        # Calculate startability manually to show logic
        can_start = ScheduleService._can_start_session(start, current_time)
        print(f"📅 Slot ID: {doc.id}")
        print(f"   Subject: {subj} | Time: {start} - {end}")
        print(
            f"   Window Check: {'✅ WITHIN START WINDOW' if can_start else '❌ OUTSIDE START WINDOW'}"
        )

    # 2. Check active_sessions collection
    print("\n--- Active Sessions (Live) ---")
    active_query = (
        db.collection("active_sessions")
        .where(filter=FieldFilter("faculty_email", "==", faculty_email))
        .where(filter=FieldFilter("status", "==", "active"))
        .stream()
    )

    found_active = False
    async for doc in active_query:
        found_active = True
        print(f"🔥 LIVE SESSION FOUND: {doc.id}")
        print(f"   Data: {doc.to_dict()}")

    if not found_active:
        print("ℹ️ No session has been ignited (started) yet for this faculty.")


if __name__ == "__main__":
    asyncio.run(check_session_readiness())
