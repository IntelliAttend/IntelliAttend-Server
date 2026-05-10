import asyncio
import sys
from datetime import datetime
from google.cloud.firestore import FieldFilter

sys.path.insert(0, 'backend')
from app.core.firebase import db

async def check_faculty_schedule(faculty_email: str):
    """Check complete weekly schedule for a faculty"""
    
    print(f"\n{'='*80}")
    print(f"FACULTY SCHEDULE: {faculty_email}")
    print(f"{'='*80}\n")
    
    # Get faculty info
    faculty_doc = await db.collection("faculties").document(faculty_email).get()
    if faculty_doc.exists:
        faculty_data = faculty_doc.to_dict()
        print(f"Faculty: {faculty_data.get('name', 'N/A')}")
        print(f"Email: {faculty_email}\n")
    
    # Query all slots for this faculty
    query = db.collection("timetable_slots").where(
        filter=FieldFilter("faculty_emails", "array_contains", faculty_email)
    )
    
    slots = []
    async for doc in query.stream():
        slot_data = doc.to_dict()
        slot_data["slot_id"] = doc.id
        slots.append(slot_data)
    
    if not slots:
        print("No classes assigned yet.")
        return
    
    print(f"Total classes assigned: {len(slots)}\n")
    
    # Group by day
    days_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    slots_by_day = {day: [] for day in days_order}
    
    for slot in slots:
        day = slot.get("day_of_week", "")
        if day in slots_by_day:
            slots_by_day[day].append(slot)
    
    # Cache for enrichment
    subjects_cache = {}
    classrooms_cache = {}
    sections_cache = {}
    
    async for doc in db.collection("subjects").stream():
        subjects_cache[doc.id] = doc.to_dict()
    async for doc in db.collection("classrooms").stream():
        classrooms_cache[doc.id] = doc.to_dict()
    async for doc in db.collection("sections").stream():
        sections_cache[doc.id] = doc.to_dict()
    
    # Print schedule by day
    for day in days_order:
        day_slots = slots_by_day.get(day, [])
        if not day_slots:
            continue
        
        day_slots.sort(key=lambda x: x.get("period", 0))
        
        print(f"{day.upper()}")
        print("-" * 80)
        
        for slot in day_slots:
            subject_id = slot.get("subject_id", "")
            classroom_id = slot.get("classroom_id", "")
            section_id = slot.get("section_id", "")
            
            # Get names from cache
            subject_data = subjects_cache.get(subject_id, {})
            subject_name = subject_data.get("name", subject_id)
            subject_code = subject_data.get("code", subject_id)
            
            classroom_data = classrooms_cache.get(classroom_id, {})
            room_number = classroom_data.get("room_number", classroom_id)
            
            section_data = sections_cache.get(section_id, {})
            section_name = section_data.get("section_name", section_id)
            
            period = slot.get("period", "?")
            start_time = slot.get("start_time", "?")
            end_time = slot.get("end_time", "?")
            slot_type = slot.get("slot_type", "L")
            
            print(f"Period {period}: {start_time} - {end_time}")
            print(f"  Subject: {subject_name} ({subject_code})")
            print(f"  Section: {section_name}")
            print(f"  Room: {room_number}")
            print(f"  Type: {'Lab' if slot_type == 'LAB' else 'Lecture'}\n")
    
    # Check for conflicts
    print(f"{'='*80}")
    print("CHECKING FOR SCHEDULING CONFLICTS")
    print(f"{'='*80}\n")
    
    # Group by day and time
    from collections import defaultdict
    schedule_map = defaultdict(list)
    
    for slot in slots:
        key = (slot.get("day_of_week"), slot.get("period"))
        schedule_map[key].append(slot)
    
    conflicts = 0
    for (day, period), slot_list in schedule_map.items():
        if len(slot_list) > 1:
            conflicts += 1
            print(f"CONFLICT on {day} Period {period}:")
            for s in slot_list:
                print(f"  - {s.get('subject_name')} in {s.get('section_id')}")
            print()
    
    if conflicts == 0:
        print("✓ NO CONFLICTS FOUND - All classes are properly scheduled!")
    else:
        print(f"Found {conflicts} scheduling conflict(s)")
    
    print(f"\n{'='*80}")

if __name__ == "__main__":
    asyncio.run(check_faculty_schedule("fac03@mrcet.ac.in"))
