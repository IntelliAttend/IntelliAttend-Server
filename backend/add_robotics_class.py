import asyncio
import os
import sys
from datetime import datetime, timezone

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def add_robotics_class():
    print("🚀 Adding Robotics class for fac99@mrcet.ac.in (6 PM - 8 PM)...")
    
    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"
    
    # 1. Ensure Course exists
    course_id = "COURSE_ROBOTICS_fac99"
    course_ref = db.collection("courses").document(course_id)
    course_doc = await course_ref.get()
    
    if not course_doc.exists:
        print(f"✨ Creating course {course_id}...")
        await course_ref.set({
            "id": course_id,
            "name": "Robotics",
            "code": "ROB101",
            "faculty_email": faculty_email,
            "section": "SEC_CSE_A",
            "room": "ROOM_401",
            "enrollment": 60,
            "syllabus_progress": 0.0
        })
    else:
        print(f"✅ Course {course_id} already exists.")

    # 2. Add Timetable Slot
    slot_id = f"slot_robotics_sunday_evening_FAC99"
    slot_ref = db.collection("timetable_slots").document(slot_id)
    
    slot_data = {
        "slot_number": 8, # Next slot
        "start_time": "18:00",
        "end_time": "20:00",
        "day_of_week": "Sunday",
        "faculty_ids": [faculty_id],
        "faculty_emails": [faculty_email],
        "subject_id": "ROBOTICS",
        "course_id": course_id,
        "section_id": "SEC_CSE_A",
        "classroom_id": "ROOM_401",
        "is_lab": False,
        "updated_at": datetime.now(timezone.utc)
    }
    
    await slot_ref.set(slot_data)
    print(f"✅ Added timetable slot: {slot_id}")
    
    # 3. Create a subject doc if needed
    subject_ref = db.collection("subjects").document("ROBOTICS")
    subject_doc = await subject_ref.get()
    if not subject_doc.exists:
        print("✨ Creating subject 'ROBOTICS'...")
        await subject_ref.set({
            "code": "ROBOTICS",
            "name": "Robotics",
            "department": "CSE"
        })

    print("🏁 Done!")

if __name__ == "__main__":
    asyncio.run(add_robotics_class())
