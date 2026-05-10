import asyncio
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def final_check():
    print("--- Checking SmartBoard Registration ---")
    # Finding the specific board from the screenshot time
    boards = await db.collection('smart_boards').get()
    for b in boards:
        data = b.to_dict()
        print(f"Board: {b.id}")
        print(f"  room_id: {data.get('room_id')}")
        print(f"  classroom_id: {data.get('classroom_id')}")
        print(f"  device_name: {data.get('device_name')}")

    print("\n--- Checking Saturday Slots for CSE-45 ---")
    slots = await db.collection('timetable_slots')\
        .where(filter=FieldFilter("classroom_id", "==", "CSE-45"))\
        .where(filter=FieldFilter("day_of_week", "==", "Saturday"))\
        .get()
    
    if not slots:
        print("❌ NO SATURDAY SLOTS FOUND FOR CSE-45!")
    else:
        print(f"Found {len(slots)} Saturday slots:")
        for s in slots:
            data = s.to_dict()
            print(f"Slot ID: {s.id}")
            print(f"  start_time: '{data.get('start_time')}'")
            print(f"  end_time: '{data.get('end_time')}'")
            print(f"  subject_name: '{data.get('subject_name')}'")
            print(f"  faculty_name: '{data.get('faculty_name')}'")
            print(f"  day_of_week: '{data.get('day_of_week')}'")
            print(f"  classroom_id: '{data.get('classroom_id')}'")

if __name__ == "__main__":
    asyncio.run(final_check())
