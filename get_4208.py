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

async def get_4208_timetable():
    print(f"\n{'='*80}")
    print(f"FETCHING TIMETABLE FOR ROOM 4208")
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
    
    # Group by day
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    for day in days:
        day_slots = [s for s in slots if s.get("day_of_week") == day]
        if not day_slots:
            continue
        
        print(f"\n{day.upper()}")
        print("-" * 80)
        # Sort by start time
        day_slots.sort(key=lambda x: x.get("start_time", ""))
        for s in day_slots:
            print(f"ID: {s['slot_id']}")
            print(f"  Time: {s.get('start_time')} - {s.get('end_time')}")
            print(f"  Subject: {s.get('subject_name')} ({s.get('subject_id')})")
            print(f"  Section: {s.get('section_id')}")
            print(f"  Faculty: {s.get('faculty_emails') or s.get('faculty_ids')}")
            print(f"  Last Modified: {s.get('last_modified') or s.get('updated_at')}")
            print("")

if __name__ == "__main__":
    asyncio.run(get_4208_timetable())
