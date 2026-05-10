import asyncio
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def migrate_slots():
    print("🚀 Starting migration of Saturday slots from CSE-LH-01 to CSE-45...")
    
    slots_lho1 = await db.collection('timetable_slots')\
        .where(filter=FieldFilter("classroom_id", "==", "CSE-LH-01"))\
        .where(filter=FieldFilter("day_of_week", "==", "Saturday"))\
        .get()
    
    if not slots_lho1:
        print("❌ No Saturday slots found for CSE-LH-01. Nothing to migrate.")
        return

    count = 0
    for s in slots_lho1:
        print(f"📦 Migrating slot {s.id}...")
        await db.collection('timetable_slots').document(s.id).update({
            "classroom_id": "CSE-45",
            "room_id": "CSE-45",
            "room_number": "CSE-45"
        })
        count += 1
    
    print(f"✅ Successfully migrated {count} slots to CSE-45.")

if __name__ == "__main__":
    asyncio.run(migrate_slots())
