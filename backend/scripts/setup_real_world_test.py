import asyncio
import os
import sys
from datetime import datetime, timedelta

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def setup_real_world_test():
    print("🚀 SETTING UP REAL-WORLD TEST SCENARIO")
    print("="*60)
    
    # === CONFIGURATION ===
    faculty_email = "fac03@mrcet.ac.in"
    faculty_id = "fac03"
    student_roll = "23N31A6645"
    student_email = "23n31a6645@mrcet.ac.in"
    section_id = "CSE_A_2025"
    subject_id = "CS501"
    classroom_id = "CSE-LH-01"
    room_id = "CSE-LH-01"  # Same as classroom_id for SmartBoard
    
    # Get current day and set class time to 1 hour from now
    now = datetime.now()
    current_day = now.strftime("%A")
    class_start = now + timedelta(hours=1)
    class_start_time = class_start.strftime("%H:%M")
    class_end_time = (class_start + timedelta(hours=1)).strftime("%H:%M")
    
    print(f"\n📅 Current Day: {current_day}")
    print(f"⏰ Class Time: {class_start_time} - {class_end_time}")
    
    # === 1. CREATE/FIX FACULTY RECORD ===
    print("\n1️⃣ Setting up Faculty...")
    faculty_data = {
        "id": faculty_id,
        "email": faculty_email,
        "name": "Dr. Kannaiah",
        "department": "CSE",
        "created_at": datetime.now(),
        "status": "active"
    }
    await db.collection("faculties").document(faculty_id).set(faculty_data, merge=True)
    print(f"   ✅ Faculty '{faculty_id}' created/updated")
    
    # === 2. CREATE STUDENT RECORD ===
    print("\n2️⃣ Setting up Student...")
    student_data = {
        "roll_number": student_roll,
        "email": student_email,
        "name": "Bala Seetharamanjaneyulu",
        "section_id": section_id,
        "department": "CSE",
        "year": 3,
        "status": "active",
        "created_at": datetime.now()
    }
    await db.collection("students").document(student_roll).set(student_data, merge=True)
    print(f"   ✅ Student '{student_roll}' created/updated")
    
    # === 3. CREATE SECTION ===
    print("\n3️⃣ Setting up Section...")
    section_data = {
        "section_id": section_id,
        "section_name": "CSE_A",
        "department": "CSE",
        "year": 3,
        "semester": "II-Sem",
        "batch": "2025",
        "created_at": datetime.now()
    }
    await db.collection("sections").document(section_id).set(section_data, merge=True)
    print(f"   ✅ Section '{section_id}' created/updated")
    
    # === 4. CREATE SUBJECT ===
    print("\n4️⃣ Setting up Subject...")
    subject_data = {
        "subject_id": subject_id,
        "name": "Machine Learning",
        "code": "CS501",
        "department": "CSE",
        "created_at": datetime.now()
    }
    await db.collection("subjects").document(subject_id).set(subject_data, merge=True)
    print(f"   ✅ Subject '{subject_id}' created/updated")
    
    # === 5. CREATE CLASSROOM ===
    print("\n5️⃣ Setting up Classroom...")
    classroom_data = {
        "room_id": classroom_id,
        "name": "CSE Lecture Hall 01",
        "building": "CSE Block",
        "floor": 1,
        "capacity": 60,
        "location": {
            "latitude": 17.3850,
            "longitude": 78.4867,
            "campus_id": "MRCET"
        },
        "infrastructure": {
            "wifi_bssids": ["00:11:22:33:44:55"],
            "bluetooth_beacons": ["beacon-001"]
        },
        "status": "active"
    }
    await db.collection("classrooms").document(classroom_id).set(classroom_data, merge=True)
    print(f"   ✅ Classroom '{classroom_id}' created/updated")
    
    # === 6. CREATE TIMETABLE SLOT FOR TODAY ===
    print("\n6️⃣ Creating Timetable Slot...")
    slot_id = f"{faculty_id}_{current_day.lower()}_{class_start_time.replace(':', '')}"
    timetable_data = {
        "slot_id": slot_id,
        "faculty_id": faculty_id,
        "faculty_email": faculty_email,
        "section_id": section_id,
        "subject_id": subject_id,
        "classroom_id": classroom_id,
        "room_id": room_id,
        "day": current_day,
        "day_of_week": current_day,
        "start_time": class_start_time,
        "end_time": class_end_time,
        "subject_name": "Machine Learning",
        "subject_code": "CS501",
        "room_number": "CSE-LH-01",
        "created_at": datetime.now()
    }
    await db.collection("timetable_slots").document(slot_id).set(timetable_data, merge=True)
    print(f"   ✅ Timetable slot '{slot_id}' created")
    print(f"      Faculty: {faculty_email}")
    print(f"      Subject: Machine Learning (CS501)")
    print(f"      Time: {class_start_time} - {class_end_time}")
    print(f"      Room: {classroom_id}")
    
    # === 7. UPDATE USER RECORDS ===
    print("\n7️⃣ Updating User Records...")
    
    # Faculty user
    await db.collection("users").document(faculty_email).set({
        "id": faculty_email,
        "email": faculty_email,
        "role": "faculty",
        "faculty_id": faculty_id,
        "password_hash": "$pbkdf2-sha256$29000$hPA.h9D6XwthDME4B2CMcQ$8uW3IWq7N3BsPxtXXl9wZbRniweTR2i5NghWK/2JCfQ",
        "status": "active",
        "updated_at": datetime.now()
    }, merge=True)
    print(f"   ✅ Faculty user updated")
    
    # Student user  
    await db.collection("users").document(student_email).set({
        "id": student_email,
        "email": student_email,
        "role": "student",
        "student_id": student_roll,
        "password_hash": "$pbkdf2-sha256$29000$hPA.h9D6XwthDME4B2CMcQ$8uW3IWq7N3BsPxtXXl9wZbRniweTR2i5NghWK/2JCfQ",
        "status": "active",
        "updated_at": datetime.now()
    }, merge=True)
    print(f"   ✅ Student user updated")
    
    # === 8. REGISTER SMARTBOARD TO CLASSROOM ===
    print("\n8️⃣ Registering SmartBoard...")
    smartboard_data = {
        "board_id": f"BOARD_{room_id}",
        "room_id": room_id,
        "registration": {
            "roomId": room_id,
            "roomName": "CSE Lecture Hall 01",
            "building": "CSE Block",
            "department": "CSE",
            "capacity": 60,
            "registeredAt": datetime.now(),
            "status": "active"
        },
        "status": "active",
        "last_seen": datetime.now()
    }
    await db.collection("smart_boards").document(room_id).set(smartboard_data, merge=True)
    print(f"   ✅ SmartBoard registered to room '{room_id}'")
    
    # === SUMMARY ===
    print("\n" + "="*60)
    print("✅ REAL-WORLD TEST SETUP COMPLETE!")
    print("="*60)
    print(f"\n📋 CONFIGURATION SUMMARY:")
    print(f"   Faculty: {faculty_email} (ID: {faculty_id})")
    print(f"   Student: {student_roll} ({student_email})")
    print(f"   Section: {section_id}")
    print(f"   Subject: Machine Learning (CS501)")
    print(f"   Classroom: {classroom_id}")
    print(f"   SmartBoard Room: {room_id}")
    print(f"   Class Time: {current_day} {class_start_time} - {class_end_time}")
    print(f"   Timetable Slot: {slot_id}")
    
    print(f"\n🧪 TEST FLOW:")
    print(f"   1. SmartBoard boots → Checks registration → Shows idle screen")
    print(f"   2. Faculty opens mobile app → Sees class at {class_start_time}")
    print(f"   3. Faculty taps 'Start Session' → Gets OTP")
    print(f"   4. Faculty enters OTP on SmartBoard")
    print(f"   5. SmartBoard generates QR code")
    print(f"   6. Student {student_roll} scans QR → Attendance marked")
    
    print(f"\n🚀 NEXT STEPS:")
    print(f"   1. Start backend: cd backend && python main.py")
    print(f"   2. Run SmartBoard app")
    print(f"   3. Faculty starts session via mobile")
    print(f"   4. Test the complete flow!")

if __name__ == "__main__":
    asyncio.run(setup_real_world_test())
