import asyncio

async def migrate_slots():
    print("🚀 Starting migration of Saturday slots from CSE-LH-01 to CSE-45...")
    
    
    if not slots_lho1:
        print("❌ No Saturday slots found for CSE-LH-01. Nothing to migrate.")
        return

    count = 0
    for s in slots_lho1:
        print(f"📦 Migrating slot {s.id}...")
            "classroom_id": "CSE-45",
            "room_id": "CSE-45",
            "room_number": "CSE-45"
        })
        count += 1
    
    print(f"✅ Successfully migrated {count} slots to CSE-45.")

if __name__ == "__main__":
    asyncio.run(migrate_slots())
