
import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def assign_real_test_schedule():
    fac_email = "fac03@mrcet.ac.in"
    section_id = "CSE-AIML-A_2025"
    subject_id = "R22A6951" # IoT and Its Applications
    subject_name = "IoT and Its Applications"
    subject_code = "R22A6951"
    classroom_id = "room_4208"
    room_number = "4208"
    day_name = "Friday"
    
    # Create Timetable Slot
    slot_id = f"SLOT_TEST_FAC03_FRIDAY_1948"
    print(f"📅 Updating timetable slot '{slot_id}' with REAL DATA: {subject_name}...")
    await db.collection("timetable_slots").document(slot_id).set({
        "slot_id": slot_id,
        "faculty_id": fac_email,
        "faculty_emails": [fac_email],
        "section_id": section_id,
        "subject_id": subject_id,
        "subject_name": subject_name,
        "subject_code": subject_code,
        "classroom_id": classroom_id,
        "room_number": room_number,
        "day_of_week": day_name,
        "start_time": "19:48",
        "end_time": "20:48",
        "slot_type": "L",
        "updated_at": datetime.utcnow()
    }, merge=True)
    
    print("\n✅ REAL DATA ASSIGNMENT COMPLETE!")
    print(f"Faculty: {fac_email}")
    print(f"Subject: {subject_name} ({subject_code})")
    print(f"Classroom: {room_number}")
    print(f"Time: 7:48 PM Today (Friday)")

if __name__ == "__main__":
    asyncio.run(assign_real_test_schedule())
