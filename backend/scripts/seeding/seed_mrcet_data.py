"""
MRCET Database Seed Script
Populates Firestore with MRCET institutional data and CI block infrastructure

Run: python scripts/seed_mrcet_data.py
"""

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime

import firebase_admin
from firebase_admin import firestore

from app.core.firebase import initialize_firebase

if not firebase_admin._apps:
    initialize_firebase()

db = firestore.client()

print("🌱 Seeding MRCET Data...")
print("=" * 80)

# ============================================================================
# 1. CAMPUS INFORMATION
# ============================================================================
print("\n📍 Creating Campus...")
campus_data = {
    "campus_id": "mrcet_main",
    "name": "Malla Reddy College of Engineering and Technology",
    "address": "Maisammaguda, Dhulapally (Post via Hakimpet), near Dhulapally Medchal",
    "city": "Secunderabad/Hyderabad",
    "state": "Telangana",
    "country": "India",
    "pin_code": "500014",
    "campus_size_acres": 30,
    "timezone": "Asia/Kolkata",
    "geo_boundary": {
        "center_lat": 17.5563,
        "center_lng": 78.5616,
        "geo_fence_type": "circle",
        "radius_meters": 800,  # Approx for 30 acres
    },
    "created_at": firestore.SERVER_TIMESTAMP,
}

db.collection("campuses").document("mrcet_main").set(campus_data)
print("✅ Campus created: MRCET")

# ============================================================================
# 2. DEPARTMENTS
# ============================================================================
print("\n🎓 Creating Departments...")
departments = [
    {"id": "dept_ae_001", "name": "Aeronautical Engineering", "code": "AE"},
    {"id": "dept_cse_001", "name": "Computer Science and Engineering", "code": "CSE"},
    {
        "id": "dept_ci_001",
        "name": "CSE (Artificial Intelligence and Machine Learning)",
        "code": "CI",
    },
    {"id": "dept_cs_001", "name": "CSE (Cyber Security)", "code": "CS"},
    {"id": "dept_ds_001", "name": "CSE (Data Science)", "code": "DS"},
    {"id": "dept_iot_001", "name": "CSE (Internet of Things)", "code": "IOT"},
    {"id": "dept_aids_001", "name": "Artificial Intelligence and Data Science", "code": "AIDS"},
    {"id": "dept_ece_001", "name": "Electronics & Communication Engineering", "code": "ECE"},
    {"id": "dept_eee_001", "name": "Electrical & Electronics Engineering", "code": "EEE"},
    {"id": "dept_it_001", "name": "Information Technology", "code": "IT"},
    {"id": "dept_mech_001", "name": "Mechanical Engineering", "code": "MECH"},
    {"id": "dept_mba_001", "name": "Master of Business Administration", "code": "MBA"},
    {"id": "dept_hs_001", "name": "Humanities & Sciences", "code": "H&S"},
]

for dept in departments:
    dept_data = {
        "department_id": dept["id"],
        "name": dept["name"],
        "code": dept["code"],
        "campus_id": "mrcet_main",
        "created_at": firestore.SERVER_TIMESTAMP,
    }
    db.collection("departments").document(dept["id"]).set(dept_data)
    print(f"✅ Department: {dept['code']} - {dept['name']}")

# ============================================================================
# 3. CI BLOCK
# ============================================================================
print("\n🏢 Creating CI Block...")
# Note: We're not creating a separate 'blocks' collection as it's not in the schema
# Block info is embedded in classroom data

# ============================================================================
# 4. CLASSROOMS - CI BLOCK
# ============================================================================
print("\n🚪 Creating Classrooms (CI Block)...")

# Ground Floor Rooms
ground_floor_rooms = [
    {"number": "4001", "type": "DEAN ROOM", "capacity": 1},
    {"number": "4002", "type": "LAB", "capacity": 60, "lab_name": "LAB 1"},
    {"number": "4003", "type": "WASHROOM", "capacity": 0},
    {"number": "4004", "type": "LAB", "capacity": 60, "lab_name": "LAB 2"},
    {"number": "4005", "type": "HOD ROOM", "capacity": 1},
    {"number": "4006", "type": "TBI", "capacity": 20},
]

# First Floor Rooms
first_floor_rooms = [
    {"number": "4101", "type": "CLASSROOM", "capacity": 60, "section": "II-AIDS"},
    {"number": "4102", "type": "LAB", "capacity": 60, "lab_name": "LAB 3"},
    {"number": "4104", "type": "WASHROOM", "capacity": 0},
    {"number": "4106", "type": "STAFF ROOM", "capacity": 10},
    {"number": "4108", "type": "CLASSROOM", "capacity": 60, "section": "II CSE AIML-A"},
    {"number": "4109", "type": "CLASSROOM", "capacity": 60, "section": "II CSE AIML-B"},
    {"number": "4111", "type": "WASHROOM", "capacity": 0},
    {"number": "4112", "type": "CLASSROOM", "capacity": 60, "section": "II CSE AIML-C"},
    {"number": "4113", "type": "CLASSROOM", "capacity": 60, "section": "II AIML"},
    {"number": "4114", "type": "CLASSROOM", "capacity": 60, "section": "III CSE-AIML"},
]

# Create Ground Floor rooms
for room in ground_floor_rooms:
    if room["capacity"] > 0:  # Skip washrooms for attendance system
        room_id = f"room_{room['number']}"
        classroom_data = {
            "classroom_id": room_id,
            "room_number": room["number"],
            "building": "CI Block",
            "campus_id": "mrcet_main",
            "block_id": "ci_block",
            "floor_id": "0",
            "capacity": room["capacity"],
            "coordinates": {
                "latitude": 17.5563,  # Placeholder - update with actual
                "longitude": 78.5616,  # Placeholder - update with actual
            },
            "created_at": firestore.SERVER_TIMESTAMP,
        }

        if "lab_name" in room:
            classroom_data["lab_name"] = room["lab_name"]

        db.collection("classrooms").document(room_id).set(classroom_data)
        print(f"✅ Room {room['number']}: {room['type']}")

# Create First Floor rooms
for room in first_floor_rooms:
    if room["capacity"] > 0:  # Skip washrooms
        room_id = f"room_{room['number']}"
        classroom_data = {
            "classroom_id": room_id,
            "room_number": room["number"],
            "building": "CI Block",
            "campus_id": "mrcet_main",
            "block_id": "ci_block",
            "floor_id": "1",
            "capacity": room["capacity"],
            "coordinates": {
                "latitude": 17.5565,  # Placeholder - update with actual
                "longitude": 78.5618,  # Placeholder - update with actual
            },
            "devices": {
                "smartboard_id": f"SB_{room['number']}",
                "wifi_router_id": f"WIFI_{room['number']}",
                "bluetooth_beacon_id": f"BLE_{room['number']}",
            },
            "created_at": firestore.SERVER_TIMESTAMP,
        }

        if "lab_name" in room:
            classroom_data["lab_name"] = room["lab_name"]
        if "section" in room:
            classroom_data["assigned_section"] = room["section"]

        db.collection("classrooms").document(room_id).set(classroom_data)
        print(f"✅ Room {room['number']}: {room.get('section', room['type'])}")

# ============================================================================
# 5. PLACEHOLDER: SECTIONS
# ============================================================================
print("\n📚 Creating Sample Section (Year 3 CSE-AIML)...")
print("⚠️  NOTE: Update this with actual section data!")

section_data = {
    "section_id": "ci_2025_a",
    "section_name": "A",
    "department_id": "dept_ci_001",
    "campus_id": "mrcet_main",
    "academic_year": "2025-26",
    "semester": "I-Sem",
    "year": 3,
    "default_classroom_id": "room_4114",
    "enrollment_count_cached": 60,  # PLACEHOLDER - update with actual
    "last_count_update": firestore.SERVER_TIMESTAMP,
    "created_at": firestore.SERVER_TIMESTAMP,
}

db.collection("sections").document("ci_2025_a").set(section_data)
print("✅ Section: Year 3 CSE-AIML Section A (room 4114)")
print("   ⚠️  Update enrollment_count_cached with actual student count")

# ============================================================================
# 6. PLACEHOLDER: SUBJECTS
# ============================================================================
print("\n📖 Creating Sample Subjects...")
print("⚠️  NOTE: Add actual Year 3 I-Sem subjects!")

sample_subjects = [
    {
        "id": "R22A6602",
        "name": "Machine Learning",
        "code": "R22A6602",
        "credits": 3,
        "type": "Theory",
    },
    {
        "id": "R22A6603",
        "name": "Deep Learning",  # PLACEHOLDER
        "code": "R22A6603",
        "credits": 3,
        "type": "Theory",
    },
]

for subject in sample_subjects:
    subject_data = {
        "subject_id": subject["id"],
        "subject_name": subject["name"],
        "subject_code": subject["code"],
        "department_id": "dept_ci_001",
        "credits": subject["credits"],
        "type": subject["type"],
        "created_at": firestore.SERVER_TIMESTAMP,
    }
    db.collection("subjects").document(subject["id"]).set(subject_data)
    print(f"✅ Subject: {subject['code']} - {subject['name']}")

# ============================================================================
# 7. PLACEHOLDER: FACULTY
# ============================================================================
print("\n👨‍🏫 Creating Sample Faculty...")
print("⚠️  NOTE: Add actual faculty data!")

sample_faculty = {
    "faculty_id": "faculty_kannaiah",
    "name": "Dr. Kannaiah",
    "email": "kannaiah@mrcet.ac.in",
    "department_id": "dept_ci_001",
    "designation": "Professor",
    "biometric_registered": False,  # Update after registration
    "status": "active",
    "created_at": firestore.SERVER_TIMESTAMP,
}

db.collection("faculties").document("faculty_kannaiah").set(sample_faculty)
print("✅ Faculty: Dr. Kannaiah")

# ============================================================================
# 8. PLACEHOLDER: YOUR STUDENT RECORD
# ============================================================================
print("\n👨‍🎓 Creating Your Student Record...")

your_student_data = {
    "student_id": "23N31A6645",
    "roll_number": "23N31A6645",
    "name": "Balaseetharamanjaneyulu",
    "email": "23n31a6645@mrcet.ac.in",
    "year": 3,
    "semester": "I-Sem",
    "academic_year": "2025-26",
    "branch": "CSE_AIML",
    "department_id": "dept_ci_001",
    "section_id": "ci_2025_a",
    "class_id": "4114",
    "block": "CI",
    "status": "active",
    "total_attendance_count": 0,
    "enrollment_date": datetime(2023, 8, 15),
    "created_at": firestore.SERVER_TIMESTAMP,
}

db.collection("students").document("23N31A6645").set(your_student_data)
print(f"✅ Student: {your_student_data['name']} ({your_student_data['roll_number']})")


# ============================================================================
# 9. CREATE USER ACCOUNT
# ============================================================================
print("\n🔐 Creating User Account...")

user_data = {
    "uid": "23N31A6645_user",  # Placeholder - will be Firebase Auth UID
    "email": "23n31a6645@mrcet.ac.in",
    "role": "student",
    "student_id": "23N31A6645",
    "created_at": firestore.SERVER_TIMESTAMP,
}

db.collection("users").document("23N31A6645_user").set(user_data)
print("✅ User account created")

# ============================================================================
# SUMMARY
# ============================================================================
print("\n" + "=" * 80)
print("🎉 MRCET Data Seeding Complete!")
print("=" * 80)
print("\n✅ Created:")
print("   • 1 Campus (MRCET)")
print("   • 13 Departments")
print("   • 14 Classrooms (CI Block G+1)")
print("   • 1 Section (Year 3 CSE-AIML A)")
print("   • 2 Sample Subjects")
print("   • 1 Faculty (Dr. Kannaiah)")
print("   • 1 Student (you)")

print("\n⚠️  IMPORTANT: Update These Placeholders:")
print("   1. Section enrollment count (currently 60)")
print("   2. Add remaining subjects for Year 3 I-Sem")
print("   3. Add remaining faculty members")
print("   4. Add classmate student records")
print("   5. Add timetable slots")
print("   6. Update GPS coordinates for classrooms")
print("   7. Update WiFi/BLE device IDs with actual values")

print("\n📝 Next Steps:")
print("   1. Run: python scripts/add_more_students.py (to add classmates)")
print("   2. Run: python scripts/add_timetable.py (to add schedule)")
print("   3. Test attendance flow with this data")

print("\n🚀 Database is ready for testing!")
