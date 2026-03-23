import asyncio
from google.cloud import firestore
import os
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("TimetableMigration")

# Ensure credentials are set
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend-Server/backend/serviceAccountKey.json"

async def migrate_timetable():
    db = firestore.AsyncClient(project="intelliattend-a2564")
    logger.info("🚀 Starting Timetable ID migration...")

    # 1. Fetch current faculty mapping
    fac_docs = await db.collection("faculty").get()
    fac_mapping = {} # Name (normalized) -> FAC ID
    for doc in fac_docs:
        data = doc.to_dict()
        name = data.get("name", "").lower().replace(".", "").replace(" ", "")
        fac_mapping[name] = doc.id
    
    logger.info(f"📋 Loaded {len(fac_mapping)} standardized faculty mappings.")

    # 2. Fetch all timetable slots
    slots = await db.collection("timetable_slots").get()
    updated_count = 0

    for slot in slots:
        data = slot.to_dict()
        old_ids = data.get("faculty_ids", [])
        new_ids = []
        changed = False

        for f_id in old_ids:
            if f_id.startswith("FAC") and len(f_id) == 5:
                # Already migrated or manually set
                new_ids.append(f_id)
                continue
            
            # Try to map legacy string (e.g. 'faculty_dr_gurunadham')
            # 1. Extract name part: 'dr_gurunadham'
            name_part = f_id.replace("faculty_", "").replace("_", "")
            
            # 2. Try to find match in our mapping
            best_match = None
            for fac_name, target_id in fac_mapping.items():
                if name_part in fac_name or fac_name in name_part:
                    best_match = target_id
                    break
            
            if best_match:
                logger.info(f"✨ Mapping legacy ID '{f_id}' -> {best_match} in slot {slot.id}")
                new_ids.append(best_match)
                changed = True
            else:
                logger.warning(f"⚠️ Could not map legacy ID '{f_id}' in slot {slot.id}")
                new_ids.append(f_id)

        if changed:
            # Also ensure 'faculty_id' (singular) is removed or updated for consistency if it exists
            update_data = {"faculty_ids": list(set(new_ids))}
            if "faculty_id" in data:
                update_data["faculty_id"] = new_ids[0] if new_ids else data["faculty_id"]
            
            await db.collection("timetable_slots").document(slot.id).update(update_data)
            updated_count += 1

    logger.info(f"🏁 TIMETABLE MIGRATION COMPLETE. Updated {updated_count} slots.")

if __name__ == "__main__":
    asyncio.run(migrate_timetable())
