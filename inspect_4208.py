import asyncio
import os
import sys
from google.cloud.firestore import FieldFilter

# Setup path
sys.path.insert(0, 'backend')

import os
from dotenv import load_dotenv
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

from app.core.firebase import db

async def inspect_4208_schedule():
    print(f"\n{'='*80}")
    print(f"INSPECTING SCHEDULE FOR ROOM 4208")
    print(f"{'='*80}\n")
    
    # We'll search for room_4208 and 4208
    room_ids = ["room_4208", "4208"]
    
    for rid in room_ids:
        print(f"Querying for classroom_id: {rid}...")
        query = db.collection("timetable_slots").where(
            filter=FieldFilter("classroom_id", "==", rid)
        )
        
        slots = []
        async for doc in query.stream():
            data = doc.to_dict()
            data["slot_id"] = doc.id
            slots.append(data)
            
        if not slots:
            print(f"No slots found for {rid}.\n")
            continue
            
        # Filter for Thursday and Friday
        thursday_slots = [s for s in slots if s.get("day_of_week") == "Thursday"]
        friday_slots = [s for s in slots if s.get("day_of_week") == "Friday"]
        
        print(f"Found {len(thursday_slots)} slots for Thursday.")
        for s in sorted(thursday_slots, key=lambda x: x.get("start_time", "")):
            print(f"  [{s.get('start_time')} - {s.get('end_time')}] {s.get('subject_name')} ({s.get('subject_id')}) - {s.get('faculty_ids') or s.get('faculty_emails')}")
            
        print(f"\nFound {len(friday_slots)} slots for Friday.")
        for s in sorted(friday_slots, key=lambda x: x.get("start_time", "")):
            print(f"  [{s.get('start_time')} - {s.get('end_time')}] {s.get('subject_name')} ({s.get('subject_id')}) - {s.get('faculty_ids') or s.get('faculty_emails')}")
        print("-" * 80)

if __name__ == "__main__":
    asyncio.run(inspect_4208_schedule())
