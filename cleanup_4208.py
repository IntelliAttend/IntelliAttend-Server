import asyncio
import os
import sys
from google.cloud.firestore import FieldFilter

# Setup path
sys.path.insert(0, 'backend')

from dotenv import load_dotenv
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

from app.core.firebase import db

async def cleanup_4208_schedule():
    print(f"\n{'='*80}")
    print(f"CLEANING UP SCHEDULE FOR ROOM 4208")
    print(f"{'='*80}\n")
    
    room_id = "room_4208"
    query = db.collection("timetable_slots").where(
        filter=FieldFilter("classroom_id", "==", room_id)
    )
    
    slots = []
    async for doc in query.stream():
        data = doc.to_dict()
        data["slot_id"] = doc.id
        slots.append(data)
    
    print(f"Found {len(slots)} total slots for {room_id}.")
    
    to_delete = []
    for s in slots:
        slot_id = s["slot_id"]
        # Condition for deletion:
        # 1. ID does not start with SLOT_CSE-AIML-A_2025
        # 2. Section ID is dynamic_wargame_sec or ci_2025_a
        # 3. Subject ID starts with WAR-
        if not slot_id.startswith("SLOT_CSE-AIML-A_2025") or \
           s.get("section_id") in ["dynamic_wargame_sec", "ci_2025_a"] or \
           str(s.get("subject_id")).startswith("WAR-"):
            to_delete.append(slot_id)
            
    print(f"Identified {len(to_delete)} slots for deletion.")
    
    for slot_id in to_delete:
        await db.collection("timetable_slots").document(slot_id).delete()
        print(f"  🗑️ Deleted: {slot_id}")
        
    print(f"\n{'='*80}")
    print("VERIFYING CLEAN SCHEDULE")
    print(f"{'='*80}\n")
    
    # Re-fetch
    query = db.collection("timetable_slots").where(
        filter=FieldFilter("classroom_id", "==", room_id)
    )
    
    clean_slots = []
    async for doc in query.stream():
        clean_slots.append(doc.to_dict())
        
    days = ["Thursday", "Friday"]
    for day in days:
        day_slots = [s for s in clean_slots if s.get("day_of_week") == day]
        print(f"\n{day.upper()}")
        print("-" * 80)
        day_slots.sort(key=lambda x: x.get("start_time", ""))
        for s in day_slots:
            print(f"  [{s.get('start_time')} - {s.get('end_time')}] {s.get('subject_name')} ({s.get('subject_id')}) - {s.get('faculty_emails') or s.get('faculty_ids')}")

if __name__ == "__main__":
    asyncio.run(cleanup_4208_schedule())
