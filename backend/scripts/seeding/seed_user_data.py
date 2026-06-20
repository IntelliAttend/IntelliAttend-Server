"""
Seed Balaseetharamanjaneyulu's student data into Firestore.
Run: python scripts/seed_user_data.py
"""

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import firebase_admin
from firebase_admin import firestore


if not firebase_admin._apps:
    initialize_firebase()


print("🌱 Seeding Student Data for Balaseetharamanjaneyulu...")
print("=" * 60)

# 1. Student Data
student_data = {
    "student_id": "23N31A6645",
    "name": "Balaseetharamanjaneyulu",
    "roll_number": "23N31A6645",
    "email": "23N31A6645@gmail.com",
    "class_id": "4208",
    "branch": "CSE_AIML",
    "department": "CSE department",
    "block": "4",
    "section_id": "ci_2025_a",  # From seed_complete_database.py
    "role": "student",
}

print(f"✅ Student record created for {student_data['name']} (ID: {student_data['student_id']})")

# 2. Ensure the Section exists (Linking to Complete Seed data)
    {
        "section_id": "ci_2025_a",
        "department_id": "dept_ci_001",
        "campus_id": "mrcet_main",
        "section_name": "A",
        "academic_year": "2025-26",
        "semester": "I-Sem",
        "default_classroom_id": "room_4208",
        "total_students": 60,
    },
    merge=True,
)

# 3. Create a test session for this student's class
session_id = "test_session_4208"
    {
        "session_id": session_id,
        "section_id": "ci_2025_a",
        "subject_id": "R22A6602",  # Machine Learning
        "faculty_id": "faculty_kanniaah",
        "classroom_id": "room_4208",
        "status": "active",
        "expected_location": {"latitude": 17.5563, "longitude": 78.5616, "radius_meters": 100},
    }
)
print(f"✅ Active test session created (ID: {session_id})")

print("\n" + "=" * 60)
print("🚀 Data seeded successfully! You can now test scanning.")
