import asyncio
import os
import sys
from google.cloud.firestore import FieldFilter
from dotenv import load_dotenv

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

# Load environment variables
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

# Set credentials if available
creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

from app.core.firebase import db

async def get_board_sessions(board_id: str):
    print(f"Fetching sessions for Board: {board_id}")
    print("=" * 80)
    
    # Fetch all subjects for enrichment
    subjects_cache = {}
    async for doc in db.collection("subjects").stream():
        subjects_cache[doc.id] = doc.to_dict()
    
    # Fetch all classrooms for enrichment
    classrooms_cache = {}
    async for doc in db.collection("classrooms").stream():
        classrooms_cache[doc.id] = doc.to_dict()
    
    # Fetch all faculties for enrichment
    faculties_cache = {}
    async for doc in db.collection("faculties").stream():
        faculties_cache[doc.id] = doc.to_dict()
        
    # Query timetable_slots for this board
    query = (db.collection("timetable_slots")
        .where(filter=FieldFilter("smart_board_id", "==", board_id)))
    
    slots = []
    async for doc in query.stream():
        slot_data = doc.to_dict()
        slot_data["slot_id"] = doc.id
        slots.append(slot_data)
    
    if not slots:
        print(f"No sessions found for board {board_id}")
        return
    
    # Group slots by day
    days_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    slots_by_day = {day: [] for day in days_order}
    
    for slot in slots:
        day = slot.get("day_of_week", "")
        if day in slots_by_day:
            slots_by_day[day].append(slot)
            
    for day in days_order:
        day_slots = slots_by_day.get(day, [])
        if not day_slots:
            continue
            
        day_slots.sort(key=lambda x: (x.get("period", 0), x.get("start_time", "")))
        
        print(f"\n{day.upper()}")
        print("-" * 80)
        
        for slot in day_slots:
            subject_id = slot.get("subject_id", "")
            classroom_id = slot.get("classroom_id", "")
            faculty_emails = slot.get("faculty_emails", [])
            section_id = slot.get("section_id", "N/A")
            
            subject_data = subjects_cache.get(subject_id, {})
            subject_name = subject_data.get("name", subject_id)
            
            classroom_data = classrooms_cache.get(classroom_id, {})
            room_number = classroom_data.get("room_number", classroom_id)
            
            faculty_names = []
            for faculty_email in faculty_emails:
                faculty_data = faculties_cache.get(faculty_email, {})
                faculty_names.append(faculty_data.get("name", faculty_email))
                
            period = slot.get("period", "?")
            start_time = slot.get("start_time", "?")
            end_time = slot.get("end_time", "?")
            
            print(f"Period {period}: {start_time} - {end_time}")
            print(f"  Subject: {subject_name} ({subject_id})")
            print(f"  Section: {section_id}")
            print(f"  Faculty: {', '.join(faculty_names) if faculty_names else 'N/A'}")
            print()

    # Also check for Active Sessions
    print("\nACTIVE SESSIONS")
    print("-" * 80)
    active_query = (db.collection("ActiveSessions")
                   .where(filter=FieldFilter("smart_board_id", "==", board_id))
                   .where(filter=FieldFilter("status", "==", "active")))
    
    active_found = False
    async for doc in active_query.stream():
        active_found = True
        data = doc.to_dict()
        print(f"ID: {doc.id}")
        print(f"  Course: {data.get('course_name')}")
        print(f"  Faculty: {data.get('faculty_name')}")
        print(f"  Started: {data.get('last_sync')}")
        
    if not active_found:
        print("No active sessions currently.")

if __name__ == "__main__":
    asyncio.run(get_board_sessions("IASB-4208"))
