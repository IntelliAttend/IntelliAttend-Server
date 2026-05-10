import asyncio
import os
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def inspect_saturday():
    print("--- Checking SmartBoard Registrations ---")
    boards = await db.collection('smart_boards').get()
    for board in boards:
        data = board.to_dict()
        print(f"Board ID: {board.id}")
        print(f"  classroom_id: {data.get('classroom_id')}")
        print(f"  room_id: {data.get('room_id')}")
        print(f"  status: {data.get('status')}")
    
    print("\n--- Checking Saturday Classes for CSE-45 ---")
    slots_cse45 = await db.collection('timetable_slots')\
        .where(filter=FieldFilter("classroom_id", "==", "CSE-45"))\
        .where(filter=FieldFilter("day_of_week", "==", "Saturday"))\
        .get()
    
    if slots_cse45:
        print(f"Found {len(slots_cse45)} slots for CSE-45 on Saturday:")
        for s in slots_cse45:
            print(f"  {s.id}: {s.to_dict()}")
    else:
        print("No slots found for CSE-45 on Saturday.")

    print("\n--- Checking Saturday Classes for CSE-LH-01 ---")
    slots_lho1 = await db.collection('timetable_slots')\
        .where(filter=FieldFilter("classroom_id", "==", "CSE-LH-01"))\
        .where(filter=FieldFilter("day_of_week", "==", "Saturday"))\
        .get()
    
    if slots_lho1:
        print(f"Found {len(slots_lho1)} slots for CSE-LH-01 on Saturday:")
        for s in slots_lho1:
            print(f"  {s.id}: {s.to_dict()}")
    else:
        print("No slots found for CSE-LH-01 on Saturday.")

    # Also check Friday just in case
    print("\n--- Checking Friday Classes for CSE-45 (Verification) ---")
    slots_friday = await db.collection('timetable_slots')\
        .where(filter=FieldFilter("classroom_id", "==", "CSE-45"))\
        .where(filter=FieldFilter("day_of_week", "==", "Friday"))\
        .get()
    if slots_friday:
        print(f"Found {len(slots_friday)} slots for CSE-45 on Friday.")
    else:
        print("No slots found for CSE-45 on Friday.")

if __name__ == "__main__":
    asyncio.run(inspect_saturday())
