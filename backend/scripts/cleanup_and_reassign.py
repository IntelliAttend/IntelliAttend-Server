import asyncio
import os
import sys
from datetime import datetime, timezone
from app.core.firebase import db

# Add project root to path
sys.path.append(os.getcwd())

async def cleanup_and_reassign():
    section_id = "SEC_REALTIME_TEST"
    
    print(f"🧹 Cleaning up all existing slots for {section_id}...")
    
    # 1. Delete all existing slots for this section
    slots_query = await db.collection("timetable_slots").where("section_id", "==", section_id).get()
    batch = db.batch()
    for doc in slots_query:
        batch.delete(doc.reference)
    await batch.commit()
    print(f"✅ Deleted {len(slots_query)} old slots.")

    # 2. Re-assign the 9:55 PM classes
    faculty_id = "FAC03"
    faculty_email = "fac03@mrcet.ac.in"
    classroom_id = "SMART_LAB_101"
    day_of_week = "Wednesday"

    classes = [
        {"id": "LIVE1", "name": "Real-time Class 1", "code": "TEST-101", "start": "21:55", "end": "22:40", "slot": 1},
        {"id": "LIVE2", "name": "Real-time Class 2", "code": "TEST-102", "start": "22:40", "end": "23:25", "slot": 2},
        {"id": "LIVE3", "name": "Real-time Class 3", "code": "TEST-103", "start": "23:25", "end": "00:10", "slot": 3},
        {"id": "LIVE4", "name": "Real-time Class 4", "code": "TEST-104", "start": "00:10", "end": "00:55", "slot": 4},
        {"id": "LIVE5", "name": "Real-time Class 5", "code": "TEST-105", "start": "00:55", "end": "01:40", "slot": 5},
    ]

    for cls in classes:
        subject_id = cls["id"]
        course_id = f"COURSE_{subject_id}_{faculty_id}"
        slot_id = f"slot_{subject_id.lower()}_{day_of_week.lower()}_{section_id.lower()}"
        
        await db.collection("timetable_slots").document(slot_id).set({
            "slot_number": cls["slot"],
            "start_time": cls["start"],
            "end_time": cls["end"],
            "day_of_week": day_of_week,
            "faculty_ids": [faculty_id, faculty_email],
            "faculty_emails": [faculty_email, faculty_id],
            "subject_id": subject_id,
            "course_id": course_id,
            "section_id": section_id,
            "classroom_id": classroom_id,
            "is_lab": False,
            "updated_at": datetime.now(timezone.utc)
        })
        print(f"📅 Assigned {cls['name']} ({cls['start']} - {cls['end']})")

    print("\n🏁 Cleanup and Re-assignment complete!")

if __name__ == "__main__":
    asyncio.run(cleanup_and_reassign())
