import asyncio
import os
import sys
from datetime import datetime, timezone
from app.core.firebase import db

# Add project root to path
sys.path.append(os.getcwd())

async def assign_unified_schedule():
    faculty_id = "FAC03"
    faculty_email = "fac03@mrcet.ac.in"
    section_id = "SEC_REALTIME_TEST"
    classroom_id = "SMART_LAB_101"
    day_of_week = "Wednesday"  # April 29, 2026 is Wednesday

    print(f"🚀 Starting unified assignment for Faculty {faculty_id} and Students 23, 3186645...")

    # 1. Ensure Faculty exists
    faculty_ref = db.collection("faculties").document(faculty_id)
    await faculty_ref.set({
        "faculty_id": faculty_id,
        "name": "Prof. Faculty Three",
        "email": faculty_email,
        "department": "CSE",
        "status": "active",
        "updated_at": datetime.now(timezone.utc)
    }, merge=True)
    print(f"✅ Faculty {faculty_id} ready.")

    # 2. Ensure Section exists
    section_ref = db.collection("sections").document(section_id)
    await section_ref.set({
        "id": section_id,
        "name": "Real-time Test Section",
        "department": "CSE",
        "academic_year": "2025-26"
    }, merge=True)
    print(f"✅ Section {section_id} ready.")

    # 3. Ensure Students exist and are in the section
    students = [
        {"id": "23@mrcet.ac.in", "roll": "23", "name": "Student 23"},
        {"id": "23n31a6645@gmail.com", "roll": "23N31A6645", "name": "Student 6645"}
    ]
    for s in students:
        student_ref = db.collection("students").document(s["id"])
        await student_ref.set({
            "student_id": s["roll"],
            "roll_number": s["roll"],
            "name": s["name"],
            "email": s["id"],
            "section_id": section_id,
            "status": "active",
            "updated_at": datetime.now(timezone.utc)
        }, merge=True)
        print(f"✅ Student {s['roll']} ({s['id']}) ready and assigned to {section_id}.")

    # 4. Classes to add (Starting from 21:55 - Now)
    classes = [
        {"id": "LIVE1", "name": "Real-time Class 1", "code": "TEST-101", "start": "21:55", "end": "22:40", "slot": 1},
        {"id": "LIVE2", "name": "Real-time Class 2", "code": "TEST-102", "start": "22:40", "end": "23:25", "slot": 2},
        {"id": "LIVE3", "name": "Real-time Class 3", "code": "TEST-103", "start": "23:25", "end": "00:10", "slot": 3},
        {"id": "LIVE4", "name": "Real-time Class 4", "code": "TEST-104", "start": "00:10", "end": "00:55", "slot": 4},
        {"id": "LIVE5", "name": "Real-time Class 5", "code": "TEST-105", "start": "00:55", "end": "01:40", "slot": 5},
    ]

    for cls in classes:
        subject_id = cls["id"]
        course_id = f"COURSE_{subject_id}_{faculty_id}"

        # Ensure Subject exists
        await db.collection("subjects").document(subject_id).set({
            "code": cls["code"],
            "name": cls["name"],
            "department": "CSE"
        }, merge=True)

        # Ensure Course exists
        await db.collection("subjects").document(course_id).set({
            "id": course_id,
            "name": cls["name"],
            "subject_id": subject_id,
            "faculty_email": faculty_email,
            "faculty_id": faculty_id,
            "section": section_id,
            "room": classroom_id,
            "updated_at": datetime.now(timezone.utc)
        }, merge=True)

        # Add Timetable Slot
        slot_id = f"slot_{subject_id.lower()}_{day_of_week.lower()}_{section_id.lower()}"
        await db.collection("timetable_slots").document(slot_id).set({
            "slot_number": cls["slot"],
            "start_time": cls["start"],
            "end_time": cls["end"],
            "day_of_week": day_of_week,
            "faculty_ids": [faculty_id],
            "faculty_emails": [faculty_email],
            "subject_id": subject_id,
            "course_id": course_id,
            "section_id": section_id,
            "classroom_id": classroom_id,
            "is_lab": False,
            "updated_at": datetime.now(timezone.utc)
        })
        print(f"📅 Assigned {cls['name']} ({cls['start']} - {cls['end']}) in {classroom_id}")

    print("\n🏁 Unified schedule assignment completed successfully!")

if __name__ == "__main__":
    asyncio.run(assign_unified_schedule())
