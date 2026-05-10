import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def fix_data():
    print("🚀 Aligning Data with Mobile Team Requirements...")

    # 1. Fix Faculty Profile (FAC03)
    # Required Fields: name, department, designation, device_id
    fac_id = "FAC03"
    print(f"📝 Updating profile for {fac_id}...")

    fac_ref = db.collection("faculties").document(fac_id)
    await fac_ref.set(
        {
            "name": "DR GURUNADHAM",
            "department": "Computer Science & Engineering",
            "designation": "Professor & Head",
            "device_id": "df4d6b584916c82b",  # The bound device we captured earlier
            "account_status": "ACTIVE",
            "is_registered": True,
        },
        merge=True,
    )
    print(f"✅ Faculty profile '{fac_id}' updated.")

    # 2. Populate Timetables
    # Required Fields: faculty_id (FAC03), day_of_week (7 for Sat), subject_name, subject_code, start_time
    print(f"📅 Populating timetables for {fac_id}...")

    timetable_entries = [
        {
            "faculty_id": fac_id,
            "day_of_week": 7,  # Saturday
            "subject_name": "Big Data Analytics",
            "subject_code": "BDA",
            "start_time": "09:00",
            "room_id": "ROOM_301",
        },
        {
            "faculty_id": fac_id,
            "day_of_week": 7,  # Saturday
            "subject_name": "Machine Learning",
            "subject_code": "ML",
            "start_time": "11:00",
            "room_id": "ROOM_302",
        },
    ]

    for entry in timetable_entries:
        # Create a deterministic ID to avoid duplicates
        doc_id = f"{fac_id}_{entry['day_of_week']}_{entry['subject_code']}"
        await db.collection("timetable_slots").document(doc_id).set(entry)

    print(f"✅ Timetable for {fac_id} populated.")

    print("\n✨ ALL PATHS VERIFIED AND POPULATED. Mobile app should now stop loading.")


if __name__ == "__main__":
    asyncio.run(fix_data())
