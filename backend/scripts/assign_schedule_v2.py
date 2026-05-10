
import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def assign_schedule():
    print("🚀 Assigning 5:45 PM Class for Faculty and Student...")
    
    fac_email = "fac03@mrcet.ac.in"
    student_email = "23n31a6645@mrcet.ac.in"
    section_id = "CSE_A_2026"
    subject_id = "AI_CS401"
    classroom_id = "ROOM_304"
    day_name = "Wednesday"
    
    # 1. Ensure Section exists
    print(f"📦 Ensuring section '{section_id}' exists...")
    await db.collection("sections").document(section_id).set({
        "section_name": "A",
        "department": "CSE",
        "year": 3,
        "batch": "2026"
    }, merge=True)
    
    # 2. Ensure Subject exists
    print(f"📚 Ensuring subject '{subject_id}' exists...")
    await db.collection("subjects").document(subject_id).set({
        "name": "Artificial Intelligence",
        "code": "CS401",
        "department": "CSE"
    }, merge=True)
    
    # 3. Ensure Classroom exists
    print(f"🏫 Ensuring classroom '{classroom_id}' exists...")
    await db.collection("classrooms").document(classroom_id).set({
        "room_number": "304",
        "building": "Main Block",
        "floor": 3
    }, merge=True)
    
    # 4. Link Student to Section
    print(f"🔗 Linking student '{student_email}' to section '{section_id}'...")
    await db.collection("students").document(student_email).set({
        "section_id": section_id,
        "department": "CSE",
        "is_registered": True
    }, merge=True)
    
    # 5. Create Timetable Slot
    slot_id = f"SLOT_{fac_email.split('@')[0]}_{day_name}_1745"
    print(f"📅 Creating timetable slot '{slot_id}'...")
    await db.collection("timetable_slots").document(slot_id).set({
        "faculty_id": fac_email,
        "section_id": section_id,
        "subject_id": subject_id,
        "classroom_id": classroom_id,
        "day": day_name,
        "day_of_week": day_name,
        "start_time": "17:45",
        "end_time": "18:45",
        # Adding legacy fields for compatibility
        "faculty_emails": [fac_email],
        "subject_name": "Artificial Intelligence",
        "subject_code": "CS401",
        "room_number": "304"
    }, merge=True)
    
    print("\n✅ DATA ASSIGNMENT COMPLETE!")
    print(f"Faculty: {fac_email}")
    print(f"Student: {student_email}")
    print(f"Class: Artificial Intelligence (CS401) at 5:45 PM Today")

if __name__ == "__main__":
    asyncio.run(assign_schedule())
