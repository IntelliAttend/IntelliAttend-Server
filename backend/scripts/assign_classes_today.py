import asyncio
import os
import sys
from datetime import datetime, timezone

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def assign_classes_today():
    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"
    day_of_week = "Wednesday"

    print(f"🚀 Assigning classes for {faculty_id} ({faculty_email}) for {day_of_week}...")

    classes = [
        {
            "id": "M1",
            "name": "Mathematics I",
            "code": "M1-101",
            "room": "ROOM_501",
            "start": "09:00",
            "end": "10:00",
            "slot": 1,
        },
        {
            "id": "M2",
            "name": "Mathematics II",
            "code": "M2-201",
            "room": "ROOM_502",
            "start": "10:00",
            "end": "11:00",
            "slot": 2,
        },
        {
            "id": "M3",
            "name": "Mathematics III",
            "code": "M3-301",
            "room": "ROOM_503",
            "start": "11:15",
            "end": "12:15",
            "slot": 3,
        },
        {
            "id": "STATS",
            "name": "Statistics",
            "code": "STATS-401",
            "room": "ROOM_504",
            "start": "12:15",
            "end": "13:15",
            "slot": 4,
        },
    ]

    for cls in classes:
        subject_id = cls["id"]
        course_id = f"COURSE_{subject_id}_{faculty_id}"

        # 1. Ensure Subject exists
        subject_ref = db.collection("subjects").document(subject_id)
        subject_doc = await subject_ref.get()
        if not subject_doc.exists:
            print(f"✨ Creating subject '{subject_id}'...")
            await subject_ref.set(
                {
                    "code": subject_id,
                    "name": cls["name"],
                    "department": "BSH",  # Basic Sciences & Humanities
                }
            )

        # 2. Ensure Course exists
        course_ref = db.collection("subjects").document(course_id)
        course_doc = await course_ref.get()
        if not course_doc.exists:
            print(f"✨ Creating course {course_id}...")
            await course_ref.set(
                {
                    "id": course_id,
                    "name": cls["name"],
                    "subject_id": subject_id,
                    "faculty_email": faculty_email,
                    "section": "SEC_CSE_A",
                    "room": cls["room"],
                    "enrollment": 60,
                    "syllabus_progress": 0.0,
                    "updated_at": datetime.now(timezone.utc),
                }
            )

        # 3. Add Timetable Slot
        slot_id = f"slot_{subject_id.lower()}_{day_of_week.lower()}_{faculty_id}"
        slot_ref = db.collection("timetable_slots").document(slot_id)

        slot_data = {
            "slot_number": cls["slot"],
            "start_time": cls["start"],
            "end_time": cls["end"],
            "day_of_week": day_of_week,
            "faculty_ids": [faculty_id],
            "faculty_emails": [faculty_email],
            "subject_id": subject_id,
            "course_id": course_id,
            "section_id": "SEC_CSE_A",
            "classroom_id": cls["room"],
            "is_lab": False,
            "updated_at": datetime.now(timezone.utc),
        }

        await slot_ref.set(slot_data)
        print(f"✅ Assigned {cls['name']} ({cls['start']} - {cls['end']})")

    print("\n🏁 All classes assigned successfully.")


if __name__ == "__main__":
    asyncio.run(assign_classes_today())
