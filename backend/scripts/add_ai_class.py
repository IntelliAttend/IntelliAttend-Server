import asyncio
import os
import sys
from datetime import datetime, timezone

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def add_ai_class():
    print("🚀 Adding AI class for fac99@mrcet.ac.in (4 PM - 6 PM)...")

    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"

    # 1. Ensure Course exists
    course_id = "COURSE_AI_fac99"
    course_ref = db.collection("subjects").document(course_id)
    course_doc = await course_ref.get()

    if not course_doc.exists:
        print(f"✨ Creating course {course_id}...")
        await course_ref.set(
            {
                "id": course_id,
                "name": "Artificial Intelligence",
                "code": "AI101",
                "faculty_email": faculty_email,
                "section": "SEC_CSE_A",
                "room": "ROOM_301",
                "enrollment": 60,
                "syllabus_progress": 0.0,
            }
        )
    else:
        print(f"✅ Course {course_id} already exists.")

    # 2. Add Timetable Slot
    # Sunday is today (according to session context)
    slot_id = "slot_ai_sunday_afternoon_FAC99"
    slot_ref = db.collection("timetable_slots").document(slot_id)

    slot_data = {
        "slot_number": 7,  # Arbitrary higher number for afternoon
        "start_time": "16:00",
        "end_time": "18:00",
        "day_of_week": "Sunday",
        "faculty_ids": [faculty_id],
        "faculty_emails": [faculty_email],
        "subject_id": "AI",
        "course_id": course_id,
        "section_id": "SEC_CSE_A",
        "classroom_id": "ROOM_301",
        "is_lab": False,
        "updated_at": datetime.now(timezone.utc),
    }

    await slot_ref.set(slot_data)
    print(f"✅ Added timetable slot: {slot_id}")

    # 3. Optional: Create a subject doc if needed by the app
    subject_ref = db.collection("subjects").document("AI")
    subject_doc = await subject_ref.get()
    if not subject_doc.exists:
        print("✨ Creating subject 'AI'...")
        await subject_ref.set(
            {"code": "AI", "name": "Artificial Intelligence", "department": "CSE"}
        )

    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(add_ai_class())
