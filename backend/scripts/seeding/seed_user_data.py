"""
Seed Balaseetharamanjaneyulu's student data into Firestore.
Run: python scripts/seed_user_data.py
"""

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import firebase_admin
from firebase_admin import firestore

from app.core.firebase import initialize_firebase

if not firebase_admin._apps:
    initialize_firebase()

db = firestore.client()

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
    "created_at": firestore.SERVER_TIMESTAMP,
}

db.collection("students").document("23N31A6645").set(student_data)
print(f"✅ Student record created for {student_data['name']} (ID: {student_data['student_id']})")

# 2. Ensure the Section exists (Linking to Complete Seed data)
db.collection("sections").document("ci_2025_a").set(
    {
        "section_id": "ci_2025_a",
        "department_id": "dept_ci_001",
        "campus_id": "mrcet_main",
        "section_name": "A",
        "academic_year": "2025-26",
        "semester": "I-Sem",
        "default_classroom_id": "room_4208",
        "total_students": 60,
        "created_at": firestore.SERVER_TIMESTAMP,
    },
    merge=True,
)

# 3. Create a test session for this student's class
session_id = "test_session_4208"
db.collection("sessions").document(session_id).set(
    {
        "session_id": session_id,
        "section_id": "ci_2025_a",
        "subject_id": "R22A6602",  # Machine Learning
        "faculty_id": "faculty_kanniaah",
        "classroom_id": "room_4208",
        "status": "active",
        "start_time": firestore.SERVER_TIMESTAMP,
        "expected_location": {"latitude": 17.365028, "longitude": 78.394420, "radius_meters": 100},
        "created_at": firestore.SERVER_TIMESTAMP,
    }
)
print(f"✅ Active test session created (ID: {session_id})")

print("\n" + "=" * 60)
print("🚀 Data seeded successfully! You can now test scanning.")
