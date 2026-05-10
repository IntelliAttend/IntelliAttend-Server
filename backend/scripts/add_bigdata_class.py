import asyncio
import os
import sys
from datetime import datetime, timezone

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def add_big_data_class():
    print("🚀 Adding Big Data class for fac99@mrcet.ac.in (2 PM - 3 PM)...")

    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"
    room_id = "4028"

    # 1. Ensure Course exists
    course_id = "COURSE_BIGDATA_fac99"
    course_ref = db.collection("subjects").document(course_id)
    course_doc = await course_ref.get()

    if not course_doc.exists:
        print(f"✨ Creating course {course_id}...")
        await course_ref.set(
            {
                "id": course_id,
                "name": "Big Data Analytics",
                "code": "BDA101",
                "faculty_email": faculty_email,
                "section": "SEC_CSE_A",
                "room": room_id,
                "enrollment": 60,
                "syllabus_progress": 0.0,
                "department": "CSE",
            }
        )

    # 2. Add Timetable Slot for today (Sunday)
    slot_id = "slot_bigdata_sunday_afternoon_FAC99"
    slot_ref = db.collection("timetable_slots").document(slot_id)

    slot_data = {
        "slot_number": 6,
        "start_time": "14:00",
        "end_time": "15:00",
        "day_of_week": "Sunday",
        "faculty_ids": [faculty_id],
        "faculty_emails": [faculty_email],
        "subject_id": "BDA",
        "subject_name": "Big Data Analytics",
        "subject_code": "BDA101",
        "course_id": course_id,
        "section_id": "SEC_CSE_A",
        "classroom_id": room_id,
        "room_number": room_id,
        "is_lab": False,
        "updated_at": datetime.now(timezone.utc),
    }

    await slot_ref.set(slot_data)
    print(f"✅ Added timetable slot: {slot_id}")

    # 3. Create/Update subject doc
    subject_ref = db.collection("subjects").document("BDA")
    await subject_ref.set(
        {
            "code": "BDA101",
            "name": "Big Data Analytics",
            "subject_name": "Big Data Analytics",
            "subject_code": "BDA101",
            "department": "CSE",
        },
        merge=True,
    )

    print("🏁 Done! The app should now fetch this class directly from Firestore.")


if __name__ == "__main__":
    asyncio.run(add_big_data_class())
