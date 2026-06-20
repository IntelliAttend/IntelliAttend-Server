import asyncio
import os
import sys
from datetime import datetime, timezone

# Add project root to path
sys.path.append(os.getcwd())



async def add_maths_class():
    print("🚀 Adding Maths class for fac99@mrcet.ac.in (8 PM - 10 PM)...")

    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"

    # 1. Ensure Course exists
    course_id = "COURSE_MATHS_fac99"

    if not course_doc.exists:
        print(f"✨ Creating course {course_id}...")
            {
                "id": course_id,
                "name": "Mathematics",
                "code": "MAT101",
                "faculty_email": faculty_email,
                "section": "SEC_CSE_A",
                "room": "ROOM_501",
                "enrollment": 60,
                "syllabus_progress": 0.0,
            }
        )
    else:
        print(f"✅ Course {course_id} already exists.")

    # 2. Add Timetable Slot
    slot_id = "slot_maths_sunday_night_FAC99"

    slot_data = {
        "slot_number": 9,  # Next slot
        "start_time": "20:00",
        "end_time": "22:00",
        "day_of_week": "Sunday",
        "faculty_ids": [faculty_id],
        "faculty_emails": [faculty_email],
        "subject_id": "MATHS",
        "course_id": course_id,
        "section_id": "SEC_CSE_A",
        "classroom_id": "ROOM_501",
        "is_lab": False,
        "updated_at": datetime.now(timezone.utc),
    }

    print(f"✅ Added timetable slot: {slot_id}")

    # 3. Create a subject doc if needed
    if not subject_doc.exists:
        print("✨ Creating subject 'MATHS'...")

    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(add_maths_class())
