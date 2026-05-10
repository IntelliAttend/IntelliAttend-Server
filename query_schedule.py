import asyncio
import os
import sys
from datetime import datetime
from google.cloud.firestore import FieldFilter

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

from app.core.firebase import db

async def get_student_schedule(email: str, date_str: str = None):
    """Get schedule for a student by email"""
    
    # Get student document
    student_doc = await db.collection("students").document(email).get()
    
    if not student_doc.exists:
        print(f"Student with email {email} not found")
        return
    
    student_data = student_doc.to_dict()
    section_id = student_data.get("section_id")
    student_name = student_data.get("name", "Unknown")
    
    print(f"\nStudent: {student_name}")
    print(f"Email: {email}")
    print(f"Section: {section_id}")
    print(f"Roll Number: {student_data.get('roll_number', 'N/A')}")
    print("=" * 80)
    
    # First, fetch all subjects for enrichment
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
    
    # Query ALL timetable_slots for this section (full week)
    query = (db.collection("timetable_slots")
        .where(filter=FieldFilter("section_id", "==", section_id)))
    
    slots = []
    async for doc in query.stream():
        slot_data = doc.to_dict()
        slot_data["slot_id"] = doc.id
        slots.append(slot_data)
    
    if not slots:
        print(f"No classes scheduled for section {section_id}")
        return
    
    # Group slots by day
    days_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    slots_by_day = {day: [] for day in days_order}
    
    for slot in slots:
        day = slot.get("day_of_week", "")
        if day in slots_by_day:
            slots_by_day[day].append(slot)
    
    # Print schedule for each day
    for day in days_order:
        day_slots = slots_by_day.get(day, [])
        if not day_slots:
            continue
        
        # Sort by period
        day_slots.sort(key=lambda x: x.get("period", 0))
        
        print(f"\n{day.upper()}")
        print("-" * 80)
        
        for slot in day_slots:
            subject_id = slot.get("subject_id", "")
            classroom_id = slot.get("classroom_id", "")
            faculty_emails = slot.get("faculty_emails", [])
            
            # Get subject details from cache
            subject_data = subjects_cache.get(subject_id, {})
            subject_name = subject_data.get("name", subject_id)
            subject_code = subject_data.get("code", slot.get("subject_code", "N/A"))
            
            # Get classroom details from cache
            classroom_data = classrooms_cache.get(classroom_id, {})
            room_number = classroom_data.get("room_number", classroom_id)
            
            # Get faculty details from cache
            faculty_names = []
            for faculty_email in faculty_emails:
                faculty_data = faculties_cache.get(faculty_email, {})
                faculty_names.append(faculty_data.get("name", faculty_email))
            
            # Print slot info
            period = slot.get("period", "?")
            start_time = slot.get("start_time", "?")
            end_time = slot.get("end_time", "?")
            slot_type = slot.get("slot_type", "L")
            
            print(f"Period {period}: {start_time} - {end_time}")
            print(f"  Subject: {subject_name}")
            print(f"  Code: {subject_code}")
            print(f"  Room: {room_number}")
            print(f"  Faculty: {', '.join(faculty_names) if faculty_names else 'N/A'}")
            print(f"  Type: {'Lab' if slot_type == 'LAB' else 'Lecture'}")
            print()
    
    print("=" * 80)

if __name__ == "__main__":
    email = "23n31a6645@mrcet.ac.in"
    date = sys.argv[1] if len(sys.argv) > 1 else None
    asyncio.run(get_student_schedule(email, date))
