import asyncio
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def compare_schemas():
    print("--- Friday Slot (Sample) ---")
    friday_slots = await db.collection('timetable_slots')\
        .where(filter=FieldFilter("classroom_id", "==", "CSE-45"))\
        .where(filter=FieldFilter("day_of_week", "==", "Friday"))\
        .get()
    
    if friday_slots:
        print(f"Friday Slot {friday_slots[0].id}: {friday_slots[0].to_dict()}")
    else:
        print("No Friday slots found for CSE-45")

if __name__ == "__main__":
    asyncio.run(compare_schemas())
